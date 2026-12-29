from __future__ import annotations

import io
import json
import os
import sqlite3
import subprocess
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from chronos.cli import app
from chronos.mcp.server import MAX_MESSAGE, MCPServer, serve
from chronos.storage.db import connect, initialize_database


def request(method: str, params: Any = None, identifier: Any = 1) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": identifier,
        "method": method,
        "params": params or {},
    }


def handshake() -> list[dict[str, Any]]:
    return [
        request(
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        ),
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
    ]


def roundtrip(repo: Path, database: Path, *messages: Any) -> list[dict[str, Any]]:
    output = io.StringIO()
    serve(
        repo,
        db_path=database,
        stdin=io.StringIO("".join(json.dumps(m) + "\n" for m in messages)),
        stdout=output,
        stderr=io.StringIO(),
    )
    return [json.loads(line) for line in output.getvalue().splitlines()]


@pytest.fixture
def evidence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    repo.mkdir()
    database = initialize_database(tmp_path / "db.sqlite")
    monkeypatch.setenv("CHRONOS_DB_PATH", str(database))
    with connect(database) as db:
        for i, root in enumerate([repo, repo, tmp_path / "outside"], 1):
            db.execute(
                "INSERT INTO snapshots(id,timestamp,repo_path) VALUES (?,?,?)",
                (i, f"2026-01-0{i}T00:00:00Z", str(root)),
            )
            db.execute(
                "INSERT INTO snapshot_pins(snapshot_id,label,note) VALUES (?,?,?)",
                (i, f"pin{i}", "PASSWORD=private-pin"),
            )
        for cwd, command in [
            (str(repo), "pytest PASSWORD=private-command"),
            (str(repo), "pytest -q"),
            ("", "pytest unknown"),
            (str(tmp_path / "outside"), "pytest outside"),
        ]:
            row = db.execute(
                "INSERT INTO shell_events(timestamp,cwd,command,exit_code) "
                "VALUES ('2026-01-01T12:00:00Z',?,?,0)",
                (cwd, command),
            )
            db.execute(
                "INSERT INTO timeline_fts(source_type,source_id,shell_command) "
                "VALUES ('shell',?,?)",
                (row.lastrowid, command),
            )
    return repo, database


def call(name: str, **arguments: Any) -> dict[str, Any]:
    return request("tools/call", {"name": name, "arguments": arguments}, 2)


def data(response: dict[str, Any]) -> Any:
    assert response["result"]["isError"] is False
    return json.loads(response["result"]["content"][0]["text"])["data"]


def test_handshake_and_schemas(evidence: tuple[Path, Path]) -> None:
    replies = roundtrip(*evidence, *handshake(), request("tools/list"), request("ping"))
    assert len(replies) == 3
    assert replies[0]["result"]["protocolVersion"] == "2025-11-25"
    tools = replies[1]["result"]["tools"]
    assert {t["name"] for t in tools} == {
        "chronos_search_history",
        "chronos_timeline_diff",
        "chronos_inspect_commit",
        "chronos_last_successful_command",
        "chronos_list_pins",
    }
    assert all(t["inputSchema"]["additionalProperties"] is False for t in tools)
    assert all(t["annotations"]["readOnlyHint"] for t in tools)
    assert replies[2]["result"] == {}


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("chronos_search_history", {"query": "pytest"}),
        ("chronos_last_successful_command", {"pattern": "pytest*"}),
        ("chronos_timeline_diff", {"from_ref": "pin:pin1", "to_ref": "pin:pin2"}),
        ("chronos_list_pins", {}),
    ],
)
def test_evidence_redacted_scoped_and_readonly(
    evidence: tuple[Path, Path], name: str, arguments: dict[str, Any]
) -> None:
    before = evidence[1].read_bytes()
    response = roundtrip(*evidence, *handshake(), call(name, **arguments))[-1]
    payload = data(response)
    text = json.dumps(payload)
    assert "private-pin" not in text and "private-command" not in text
    assert "pytest unknown" not in text and "pytest outside" not in text
    assert "pin3" not in text
    assert evidence[1].read_bytes() == before
    if name == "chronos_search_history":
        assert len(payload["events"]) == 2
    if name == "chronos_timeline_diff":
        assert len(payload["shell_commands"]) == 2


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("chronos_search_history", {"query": 123}),
        ("chronos_search_history", {"query": ""}),
        ("chronos_search_history", {"query": "pytest", "sql": "DELETE FROM snapshots"}),
        ("chronos_search_history", {"query": "pytest", "repo_path": "../outside"}),
        ("chronos_inspect_commit", {"sha": "--exec=evil"}),
        ("chronos_timeline_diff", {"from_ref": True, "to_ref": "2"}),
        ("chronos_last_successful_command", {"pattern": []}),
        ("chronos_list_pins", {"repo_path": ""}),
        ("execute_fix", {"command": "echo private-value"}),
    ],
)
def test_invalid_arguments(
    evidence: tuple[Path, Path], name: str, args: dict[str, Any]
) -> None:
    response = roundtrip(*evidence, *handshake(), call(name, **args))[-1]
    assert response["error"]["code"] == -32602
    assert "private-value" not in json.dumps(response)


def test_sqlite_connections_cannot_write(evidence: tuple[Path, Path]) -> None:
    server = MCPServer(*evidence)
    with server.tools._connect() as db:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            db.execute("DELETE FROM snapshots")


def test_missing_database_not_created(tmp_path: Path) -> None:
    path = tmp_path / "missing" / "db"
    response = roundtrip(tmp_path, path, *handshake(), call("chronos_list_pins"))[-1]
    assert response["result"]["isError"]
    assert not path.parent.exists()


def test_errors_and_notifications(evidence: tuple[Path, Path]) -> None:
    replies = roundtrip(
        *evidence,
        request("tools/list"),
        [],
        {"jsonrpc": "2.0", "method": "unknown"},
        *handshake(),
        request("unknown"),
        request("ping", identifier=True),
    )
    assert [r.get("error", {}).get("code") for r in replies] == [
        -32002,
        -32600,
        None,
        -32601,
        -32600,
    ]


def test_parse_errors_recover(evidence: tuple[Path, Path]) -> None:
    output = io.StringIO()
    serve(
        evidence[0],
        db_path=evidence[1],
        stdout=output,
        stdin=io.StringIO(
            'invalid\n{"x": NaN}\n'
            + "x" * (MAX_MESSAGE + 5)
            + "\n"
            + json.dumps(request("ping"))
            + "\n"
        ),
    )
    replies = [json.loads(line) for line in output.getvalue().splitlines()]
    assert [r["error"]["code"] for r in replies[:3]] == [-32700] * 3
    assert replies[-1]["result"] == {}


def test_no_stdout_noise_or_exception_leak(
    evidence: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from chronos.mcp.server import ScopedTools

    def noisy(self: Any, **kwargs: Any) -> Any:
        print("diagnostic")
        raise RuntimeError("private-value")

    monkeypatch.setattr(ScopedTools, "search_shell_history", noisy)
    output, errors = io.StringIO(), io.StringIO()
    serve(
        evidence[0],
        db_path=evidence[1],
        stdout=output,
        stderr=errors,
        stdin=io.StringIO(
            "\n".join(
                json.dumps(m)
                for m in [*handshake(), call("chronos_search_history", query="x")]
            )
            + "\n"
        ),
    )
    replies = [json.loads(line) for line in output.getvalue().splitlines()]
    assert replies[-1]["result"]["isError"]
    assert "private-value" not in output.getvalue() + errors.getvalue()
    assert errors.getvalue() == "diagnostic\n"


def test_cli_protocol(evidence: tuple[Path, Path]) -> None:
    result = CliRunner().invoke(
        app,
        ["mcp", "--repo", str(evidence[0])],
        input="\n".join(json.dumps(m) for m in [*handshake(), request("tools/list")])
        + "\n",
    )
    assert result.exit_code == 0, result.output
    assert len([json.loads(line) for line in result.stdout.splitlines()]) == 2
    assert result.stderr == ""


def test_commit_inspection(evidence: tuple[Path, Path]) -> None:
    repo, _ = evidence
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1"}

    def git(*args: str) -> str:
        return subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.com",
                "-c",
                "commit.gpgsign=false",
                *args,
            ],
            check=True,
            capture_output=True,
            text=True,
            env=env,
        ).stdout.strip()

    git("init")
    git("commit", "--allow-empty", "-m", "TOKEN=private-commit")
    sha = git("rev-parse", "HEAD")
    payload = data(
        roundtrip(*evidence, *handshake(), call("chronos_inspect_commit", sha=sha))[-1]
    )
    assert payload["sha"] == sha
    assert payload["message"] == "[REDACTED]"


def test_symlink_scope_escape(evidence: tuple[Path, Path]) -> None:
    repo, database = evidence
    outside = repo.parent / "outside"
    outside.mkdir()
    link = repo / "link"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Directory symlinks unavailable")
    response = roundtrip(
        *evidence, *handshake(), call("chronos_list_pins", repo_path=str(link))
    )[-1]
    assert response["error"]["code"] == -32602
    with connect(database) as db:
        db.execute("UPDATE shell_events SET cwd=? WHERE cwd=''", (str(link),))
    payload = data(
        roundtrip(
            *evidence,
            *handshake(),
            call("chronos_timeline_diff", from_ref="1", to_ref="2"),
        )[-1]
    )
    assert all(
        event["command"] != "pytest unknown" for event in payload["shell_commands"]
    )


@pytest.mark.parametrize(
    "args",
    [
        {"from_ref": "1", "to_ref": "3"},
        {"from_ref": "1", "to_ref": "pin:pin3"},
    ],
)
def test_foreign_snapshot_rejected(
    evidence: tuple[Path, Path], args: dict[str, str]
) -> None:
    response = roundtrip(
        *evidence, *handshake(), call("chronos_timeline_diff", **args)
    )[-1]
    assert response["result"]["isError"]


def test_time_filter_and_invalid_query(evidence: tuple[Path, Path]) -> None:
    payload = data(
        roundtrip(
            *evidence,
            *handshake(),
            call(
                "chronos_search_history",
                query="pytest",
                start_time="2026-01-02T00:00:00Z",
            ),
        )[-1]
    )
    assert payload["events"] == []
    response = roundtrip(
        *evidence, *handshake(), call("chronos_search_history", query='"')
    )[-1]
    assert response["result"]["isError"]


def test_older_schema_not_migrated(evidence: tuple[Path, Path]) -> None:
    with connect(evidence[1]) as db:
        db.execute("PRAGMA user_version=1")
    before = evidence[1].read_bytes()
    roundtrip(*evidence, *handshake(), call("chronos_list_pins"))
    assert evidence[1].read_bytes() == before


def test_protocol_version_negotiation(evidence: tuple[Path, Path]) -> None:
    for requested, expected in [("2024-11-05", "2024-11-05"), ("future", "2025-11-25")]:
        initialize = handshake()[0]
        initialize["params"]["protocolVersion"] = requested
        assert (
            roundtrip(*evidence, initialize)[0]["result"]["protocolVersion"] == expected
        )


def test_all_annotations_and_named_handlers(evidence: tuple[Path, Path]) -> None:
    response = roundtrip(*evidence, *handshake(), request("tools/list"))[-1]
    for tool in response["result"]["tools"]:
        assert tool["annotations"] == {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        }
        assert callable(getattr(MCPServer, tool["name"]))
        assert all(type(value) is bool for value in tool["annotations"].values())


def test_rate_limit_and_recovery(
    evidence: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import Mock

    from chronos.mcp import server as module

    clock = Mock(return_value=100.0)
    monkeypatch.setattr(module.time, "monotonic", clock)
    server = MCPServer(*evidence)
    handler = Mock(return_value={"pins": []})
    monkeypatch.setattr(server, "chronos_list_pins", handler)
    params = {"name": "chronos_list_pins", "arguments": {}}
    for _ in range(module.MAX_TOOL_CALLS_PER_MINUTE):
        assert not server.call(params)["isError"]
    assert server.call(params)["isError"]
    assert handler.call_count == module.MAX_TOOL_CALLS_PER_MINUTE
    clock.return_value = 160.0
    assert not server.call(params)["isError"]
    assert handler.call_count == module.MAX_TOOL_CALLS_PER_MINUTE + 1


def test_mcp_no_python_network_calls(
    evidence: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    import socket
    from unittest.mock import Mock

    blocked = Mock(side_effect=AssertionError("Network access forbidden"))
    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(socket.socket, "connect", blocked)
    replies = roundtrip(
        *evidence,
        *handshake(),
        call("chronos_search_history", query="pytest"),
        call("chronos_timeline_diff", from_ref="1", to_ref="2"),
        call("chronos_last_successful_command", pattern="pytest*"),
        call("chronos_list_pins"),
    )
    assert all(not reply["result"]["isError"] for reply in replies[1:])
    blocked.assert_not_called()

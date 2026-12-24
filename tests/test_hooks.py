from __future__ import annotations

import os
import sqlite3
import subprocess
import time
from pathlib import Path
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from chronos.cli import app
from chronos.collectors import hook_collector
from chronos.collectors.hook_collector import HookEvent, process_event, snapshot_target
from chronos.core.hooks import render_hook
from chronos.security.redactor import REDACTED
from chronos.storage.db import connect, initialize_database, search


def payload(command: str, cwd: Path, status: int = 0) -> bytes:
    return "\0".join(
        [
            "session-123",
            "1700000000.100",
            "1700000001.250",
            str(cwd),
            str(status),
            command,
            "",
        ]
    ).encode()


def test_hook_event_redaction_and_idempotency(tmp_path: Path) -> None:
    database = tmp_path / "db"
    event = HookEvent.from_payload(payload("export TOKEN=never-store-me", tmp_path, 7))
    assert process_event(event, db_path=database) == 1
    assert process_event(event, db_path=database) is None
    with connect(database) as db:
        row = db.execute("SELECT * FROM shell_events").fetchone()
        assert row["command"] == REDACTED
        assert row["exit_code"] == 7
        assert row["cwd"] == str(tmp_path)
        assert row["duration_ms"] == pytest.approx(1150)
        assert len(search(db, "REDACTED")) == 1
        assert db.execute("SELECT count(*) FROM hook_events").fetchone()[0] == 1
        assert "never-store-me" not in "\n".join(db.iterdump())
    assert b"never-store-me" not in database.read_bytes()


@pytest.mark.parametrize(
    "command",
    [
        "git commit -m test",
        "git -C nested commit -m test",
        "pip install pytest",
        "pip3 install pytest",
        "python3 -m pip install pytest",
        "uv pip install pytest",
        "uv add pytest",
        "uv sync",
        "npm install",
        "npm ci",
        "npm i react",
        "FOO=bar command pip install pytest",
    ],
)
def test_snapshot_triggers(
    tmp_path: Path, command: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = Mock()
    monkeypatch.setattr(hook_collector, "snapshot_after_event", snapshot)
    event = HookEvent.from_payload(payload(command, tmp_path))
    process_event(event, db_path=tmp_path / "db")
    snapshot.assert_called_once()
    expected = tmp_path / "nested" if "-C nested" in command else tmp_path
    assert snapshot.call_args.args[0] == expected
    process_event(event, db_path=tmp_path / "db")
    assert snapshot.call_count == 1


@pytest.mark.parametrize(
    "command",
    [
        "echo 'git commit'",
        "printf 'pip install'",
        "git status",
        "npm test",
        "pytest",
        "echo $(npm install)",
    ],
)
def test_non_triggers(tmp_path: Path, command: str) -> None:
    assert snapshot_target(command, tmp_path) is None


def test_failed_install_and_snapshot_failure_keep_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = Mock(side_effect=ValueError("not a repository"))
    monkeypatch.setattr(hook_collector, "snapshot_after_event", snapshot)
    event = HookEvent.from_payload(payload("pip install pytest", tmp_path, 1))
    assert process_event(event, db_path=tmp_path / "failed") == 1
    snapshot.assert_not_called()
    assert (
        process_event(
            HookEvent.from_payload(payload("pip install pytest", tmp_path)),
            db_path=tmp_path / "success",
        )
        == 1
    )
    snapshot.assert_called_once()
    with connect(tmp_path / "success") as db:
        assert db.execute("SELECT count(*) FROM shell_events").fetchone()[0] == 1


@pytest.mark.parametrize(
    "data", [b"", b"bad\0", b"x" * (1024 * 1024 + 1), b"id\0nan\01\0/tmp\00\0echo\0"]
)
def test_bad_payloads(data: bytes) -> None:
    with pytest.raises(ValueError):
        HookEvent.from_payload(data)


def test_hook_cli_and_syntax(tmp_path: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(app, ["hook", "bash"])
    assert result.exit_code == 0
    assert result.output.startswith("# Chronos")
    assert "__WORKER__" not in result.output
    assert "-m chronos.collectors.hook_collector" in result.output
    assert runner.invoke(app, ["hook", "fish"]).exit_code != 0
    subprocess.run(["bash", "-n"], input=result.output, text=True, check=True)
    assert not (tmp_path / ".bashrc").exists()


def run_interactive(
    executable: list[str],
    commands: str,
    cwd: Path,
    env: dict[str, str],
    expected: set[str],
) -> tuple[str, str, list[sqlite3.Row]]:
    """Keep the interactive session alive until background recordings arrive."""
    database = Path(env["CHRONOS_DB_PATH"])
    process = subprocess.Popen(
        executable,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=cwd,
        env=env,
    )
    rows: list[sqlite3.Row] = []
    try:
        assert process.stdin is not None
        process.stdin.write(commands)
        process.stdin.flush()
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if database.exists():
                try:
                    with connect(database) as db:
                        rows = db.execute("SELECT * FROM shell_events").fetchall()
                    if expected <= {row["command"] for row in rows}:
                        break
                except sqlite3.Error:
                    # A concurrent worker may still be committing the new schema.
                    pass
            time.sleep(0.05)
        stdout, stderr = process.communicate("exit\n", timeout=10)
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()
    assert expected <= {row["command"] for row in rows}, stderr
    return stdout, stderr, rows


def run_bash(tmp_path: Path, *, setup: str = "") -> tuple[str, list[sqlite3.Row]]:
    database = tmp_path / "db"
    script = tmp_path / "hook.bash"
    script.write_text(render_hook("bash"))
    env = {
        **os.environ,
        "HOME": str(tmp_path),
        "CHRONOS_DB_PATH": str(database),
        "HISTFILE": "/dev/null",
        "TERM": "dumb",
    }
    commands = (
        f"{setup}\nsource '{script}'\nsource '{script}'\n"
        "false\nprintf 'STATUS:%s\\n' \"$?\"\n"
        "echo API_KEY=synthetic-test-value >/dev/null\ntrue\n"
    )
    stdout, _, rows = run_interactive(
        ["bash", "--noprofile", "--norc", "-i"],
        commands,
        tmp_path,
        env,
        {"true", "false", REDACTED},
    )
    return stdout, rows


@pytest.mark.parametrize(
    "setup",
    [
        "",
        "PROMPT_COMMAND='printf prompt >/dev/null'",
        "PROMPT_COMMAND=('printf prompt >/dev/null' 'true')",
    ],
)
def test_real_bash_hook_preserves_status_and_prompt(tmp_path: Path, setup: str) -> None:
    stdout, rows = run_bash(tmp_path, setup=setup)
    assert "STATUS:1" in stdout
    failures = [row for row in rows if row["command"] == "false"]
    assert len(failures) == 1
    assert failures[0]["exit_code"] == 1
    assert failures[0]["cwd"] == str(tmp_path)
    assert failures[0]["duration_ms"] >= 0
    assert any(row["command"] == REDACTED for row in rows)
    assert all("synthetic-test-value" not in row["command"] for row in rows)
    assert not any(row["command"].startswith("_chronos_") for row in rows)


def test_existing_debug_trap_is_preserved(tmp_path: Path) -> None:
    script = tmp_path / "hook.bash"
    script.write_text(render_hook("bash"))
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-i"],
        input=f"trap ':' DEBUG\nsource '{script}'\ntrap -p DEBUG\nexit\n",
        env={**os.environ, "HOME": str(tmp_path), "HISTFILE": "/dev/null"},
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert "trap -- ':' DEBUG" in result.stdout
    assert "existing DEBUG trap" in result.stderr


def test_schema_upgrade_preserves_existing_events(tmp_path: Path) -> None:
    database = initialize_database(tmp_path / "db")
    with connect(database) as db:
        db.execute("DROP TABLE hook_events")
        db.execute("PRAGMA user_version=2")
        db.execute(
            "INSERT INTO shell_events(timestamp,cwd,command) VALUES ('now','','pytest')"
        )
    initialize_database(database)
    with connect(database) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 3
        assert db.execute("SELECT command FROM shell_events").fetchone()[0] == "pytest"


@pytest.mark.parametrize("setup", ["", "precmd() { print -n ''; }"])
def test_real_zsh_hook(tmp_path: Path, setup: str) -> None:
    import shutil

    executable = shutil.which("zsh") or os.environ.get("CHRONOS_TEST_ZSH")
    if not executable:
        pytest.skip("Zsh is not installed; set CHRONOS_TEST_ZSH to test a local binary")
    script = tmp_path / "hook.zsh"
    script.write_text(render_hook("zsh"))
    database = tmp_path / "db"
    modules = os.environ.get("CHRONOS_TEST_ZSH_MODULES", "")
    module_setup = f"module_path=('{modules}' $module_path)\n" if modules else ""
    stdout, stderr, rows = run_interactive(
        [executable, "-d", "-f", "-i"],
        module_setup + setup + f"\nsource '{script}'\nsource '{script}'\n"
        "false\nprintf 'STATUS:%s\\n' \"$?\"\ntrue\n",
        tmp_path,
        {
            **os.environ,
            "HOME": str(tmp_path),
            "CHRONOS_DB_PATH": str(database),
            "TERM": "dumb",
        },
        {"true", "false"},
    )
    assert "STATUS:1" in stdout, stderr

    failures = [row for row in rows if row["command"] == "false"]
    assert len(failures) == 1, stderr
    assert failures[0]["exit_code"] == 1
    assert failures[0]["cwd"] == str(tmp_path)


def test_background_writer_does_not_block_prompt(tmp_path: Path) -> None:
    import shlex
    import sys

    release = tmp_path / "release-worker"
    script = render_hook("bash").replace(
        f"{shlex.quote(sys.executable)} -m chronos.collectors.hook_collector",
        f"while [[ ! -f {shlex.quote(str(release))} ]]; do sleep 0.01; done",
    )
    path = tmp_path / "slow-hook.bash"
    path.write_text(script)
    try:
        result = subprocess.run(
            ["bash", "--noprofile", "--norc", "-i"],
            input=(f"source '{path}'\ntrue\nprintf 'done\\n'\n: > '{release}'\nexit\n"),
            text=True,
            capture_output=True,
            timeout=5,
            env={**os.environ, "HOME": str(tmp_path), "HISTFILE": "/dev/null"},
        )
    finally:
        release.touch()
    assert "done" in result.stdout

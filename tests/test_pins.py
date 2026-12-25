from __future__ import annotations

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from textual.widgets import Label, Static
from typer.testing import CliRunner

from chronos.agent import archaeologist
from chronos.agent.tools import InvestigationTools
from chronos.cli import app
from chronos.core.differ import compare_timeline
from chronos.storage.db import (
    SCHEMA_VERSION,
    connect,
    initialize_database,
    list_pins,
    pin_snapshot,
    prune_database,
    unpin_snapshot,
)
from chronos.tui.app import ChronosApp, TimelineItem
from chronos.tui.timeline import inspect_entry, load_timeline


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path]:
    database = initialize_database(tmp_path / "db")
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CHRONOS_DB_PATH", str(database))
    with connect(database) as db:
        for identifier, repo in ((1, first), (2, first), (3, second)):
            db.execute(
                "INSERT INTO snapshots(id,timestamp,repo_path,git_commit,"
                "env_fingerprint_json) VALUES (?,?,?,?,?)",
                (
                    identifier,
                    f"2020-01-0{identifier}T00:00:00Z",
                    str(repo),
                    "a" * 40,
                    json.dumps({"package_managers": ["pip"]}),
                ),
            )
            db.execute(
                "INSERT INTO package_states VALUES (?,?,?,?)",
                (identifier, "pip", "demo", str(identifier)),
            )
    return database, first, second


def test_pin_lifecycle_preserves_omitted_metadata(
    store: tuple[Path, Path, Path],
) -> None:
    path, repo, _ = store
    assert (
        pin_snapshot(1, label="known-good", note="baseline", repo=repo, path=path) == 1
    )
    pin_snapshot(1, path=path)
    pins = list_pins(path=path)
    assert len(pins) == 1
    assert (pins[0]["label"], pins[0]["note"]) == ("known-good", "baseline")
    pin_snapshot(1, label="release-1.0", note="", path=path)
    assert list_pins(path=path)[0]["note"] == ""
    assert unpin_snapshot("release-1.0", repo=repo, path=path) == 1
    assert list_pins(path=path) == []
    with connect(path) as db:
        assert db.execute("SELECT count(*) FROM snapshots").fetchone()[0] == 3
    pin_snapshot(1, path=path)
    assert unpin_snapshot("1", path=path) == 1


@pytest.mark.parametrize(
    "label",
    [
        "",
        "has space",
        "x" * 65,
        "pin:name",
        "naïve",
        "a/b",
        "x\n",
        "[bold]",
        "API_KEY_abcdef",
    ],
)
def test_invalid_or_secret_labels_not_written(
    store: tuple[Path, Path, Path], label: str
) -> None:
    path, _, _ = store
    before = path.read_bytes()
    with pytest.raises(ValueError):
        pin_snapshot(1, label=label, path=path)
    assert path.read_bytes() == before


@pytest.mark.parametrize("label", ["a" * 64, "Release_1.2-rc", "123", "."])
def test_valid_label_boundaries(store: tuple[Path, Path, Path], label: str) -> None:
    path, _, _ = store
    pin_snapshot(1, label=label, path=path)
    assert unpin_snapshot(f"pin:{label}", path=path) == 1


def test_unique_scoped_labels_and_atomic_update(store: tuple[Path, Path, Path]) -> None:
    path, first, second = store
    pin_snapshot(1, label="base", path=path)
    pin_snapshot(2, label="other", note="keep", path=path)
    before = path.read_bytes()
    with pytest.raises(ValueError, match="already exists"):
        pin_snapshot(2, label="base", note="changed", path=path)
    assert path.read_bytes() == before
    pin_snapshot(3, label="base", path=path)
    assert len(list_pins(path=path)) == 3
    assert len(list_pins(path=path, repo=second)) == 1
    with pytest.raises(ValueError, match="ambiguous"):
        unpin_snapshot("base", path=path)
    assert unpin_snapshot("base", repo=first, path=path) == 1
    assert list_pins(path=path, repo=second)[0]["snapshot_id"] == 3


def test_concurrent_label_claims_are_serialized(store: tuple[Path, Path, Path]) -> None:
    path, _, _ = store

    def claim(identifier: int) -> bool:
        try:
            pin_snapshot(identifier, label="baseline", path=path)
            return True
        except ValueError:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(claim, [1, 2]))
    assert sorted(results) == [False, True]
    assert len(list_pins(path=path)) == 1


def test_scope_and_missing_snapshot_fail_safely(store: tuple[Path, Path, Path]) -> None:
    path, _, second = store
    for identifier in (0, -1, 999):
        with pytest.raises(ValueError):
            pin_snapshot(identifier, path=path)
    with pytest.raises(ValueError, match="selected repository"):
        pin_snapshot(1, repo=second, path=path)
    pin_snapshot(1, label="base", path=path)
    with pytest.raises(ValueError, match="not pinned"):
        unpin_snapshot("1", repo=second, path=path)
    with pytest.raises(ValueError, match="Unknown pin"):
        unpin_snapshot("missing", path=path)
    assert list_pins(path=path)[0]["snapshot_id"] == 1


@pytest.mark.parametrize(
    "note",
    [
        "API_KEY=do-not-store",
        "TOKEN=do-not-store",
        "PASSWORD=do-not-store",
        "AUTH=do-not-store",
        "CREDENTIAL=do-not-store",
        "SECRET=do-not-store",
        "API_\x1b[31mKEY=do-not-store",
    ],
)
def test_notes_redacted_before_sqlite(
    store: tuple[Path, Path, Path], note: str
) -> None:
    path, _, _ = store
    pin_snapshot(1, note=note, path=path)
    assert list_pins(path=path)[0]["note"] == "[REDACTED]"
    assert b"do-not-store" not in path.read_bytes()
    with pytest.raises(ValueError, match="4000"):
        pin_snapshot(1, note="a" * 4001, path=path)


def test_label_diff_resolution_scope_and_read_only(
    store: tuple[Path, Path, Path],
) -> None:
    path, first, second = store
    pin_snapshot(1, label="base", path=path)
    pin_snapshot(2, label="current", path=path)
    before = path.read_bytes()
    result = compare_timeline("pin:base", "pin:current", db_path=path)
    assert (result.start.id, result.end.id) == (1, 2)
    assert result.environment.packages[0].before == "1"
    assert result.environment.packages[0].after == "2"
    assert path.read_bytes() == before
    pin_snapshot(3, label="base", path=path)
    with pytest.raises(ValueError, match="ambiguous"):
        compare_timeline("pin:base", 2, db_path=path)
    assert compare_timeline("pin:base", 2, repo=first, db_path=path).start.id == 1
    with pytest.raises(ValueError, match="Unknown pin"):
        compare_timeline("pin:base", "pin:current", repo=second, db_path=path)
    with pytest.raises(ValueError, match="Unknown pin"):
        compare_timeline("pin:BASE", 2, repo=first, db_path=path)
    with pytest.raises(ValueError, match="later"):
        compare_timeline("pin:current", "pin:base", repo=first, db_path=path)


def test_cli_pin_list_diff_export_unpin(store: tuple[Path, Path, Path]) -> None:
    path, repo, _ = store
    runner = CliRunner()
    assert runner.invoke(app, ["pins"]).output.strip() == "No pinned snapshots."
    result = runner.invoke(
        app,
        ["pin", "1", "--label", "base", "--note", "TOKEN=hidden", "--repo", str(repo)],
    )
    assert result.exit_code == 0, result.output
    assert runner.invoke(app, ["pin", "2", "--label", "current"]).exit_code == 0
    result = runner.invoke(app, ["pins", "--repo", str(repo)], terminal_width=200)
    assert result.exit_code == 0
    assert "base" in result.output and "[REDACTED]" in result.output
    assert "hidden" not in result.output and "2020-01-01" in result.output
    before = path.read_bytes()
    for command in ("diff", "export"):
        result = runner.invoke(
            app, [command, "--from", "pin:base", "--to", "pin:current"]
        )
        assert result.exit_code == 0, result.output
        assert "demo" in result.output
        assert path.read_bytes() == before
    assert runner.invoke(app, ["unpin", "base", "--repo", str(repo)]).exit_code == 0
    result = runner.invoke(app, ["diff", "--from", "pin:base", "--to", "2"])
    assert result.exit_code == 1 and "Unknown pin" in result.output
    assert runner.invoke(app, ["pin", "999"]).exit_code == 1


def test_prune_protects_pins_until_unpinned(store: tuple[Path, Path, Path]) -> None:
    path, _, _ = store
    pin_snapshot(1, label="base", path=path)
    result = prune_database(
        1, keep_snapshots=0, path=path, now=datetime(2026, 12, 25, tzinfo=UTC)
    )
    assert result.snapshots == 2
    assert list_pins(path=path)[0]["snapshot_id"] == 1
    unpin_snapshot("base", path=path)
    assert prune_database(1, keep_snapshots=0, path=path).snapshots == 1


def test_legacy_v4_pins_survive_explicit_migration(
    store: tuple[Path, Path, Path],
) -> None:
    path, repo, _ = store
    with connect(path) as db:
        db.executescript("""
            DROP TABLE snapshot_pins;
            CREATE TABLE snapshot_pins (
                snapshot_id INTEGER PRIMARY KEY
                    REFERENCES snapshots(id) ON DELETE CASCADE
            );
            INSERT INTO snapshot_pins VALUES (1);
            PRAGMA user_version=4;
        """)
    before = path.read_bytes()
    assert list_pins(path=path)[0]["label"] is None
    assert "[PINNED]" in load_timeline(path, repo).entries[0].label
    with pytest.raises(ValueError, match="chronos init"):
        pin_snapshot(1, label="base", path=path)
    assert path.read_bytes() == before
    initialize_database(path)
    initialize_database(path)
    assert list_pins(path=path)[0]["snapshot_id"] == 1
    pin_snapshot(1, label="base", path=path)
    with connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        db.execute("DELETE FROM snapshots WHERE id=1")
    assert list_pins(path=path) == []


def test_missing_and_future_databases_unchanged(tmp_path: Path) -> None:
    path = tmp_path / "missing"
    for action in (
        lambda: pin_snapshot(1, path=path),
        lambda: unpin_snapshot("1", path=path),
        lambda: list_pins(path=path),
    ):
        with pytest.raises(ValueError, match="chronos init"):
            action()
        assert not path.exists()
    initialize_database(path)
    with connect(path) as db:
        db.execute(f"PRAGMA user_version={SCHEMA_VERSION + 1}")
    before = path.read_bytes()
    with pytest.raises(ValueError, match="newer"):
        list_pins(path=path)
    assert path.read_bytes() == before


def test_ask_uses_pin_context_and_real_diff_tool(
    store: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    path, repo, _ = store
    pin_snapshot(1, label="base", note="TOKEN=hidden", path=path)
    pin_snapshot(2, label="current", path=path)
    context = InvestigationTools(repo=repo, db_path=path).context()
    assert {p["label"] for p in context["pins"]} == {"base", "current"}
    assert "hidden" not in json.dumps(context)
    calls = []

    def completion(**kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs)
        messages = [m for m in kwargs["messages"] if m["role"] == "tool"]
        if not messages:
            message = {
                "tool_calls": [
                    {
                        "id": "pin-diff",
                        "type": "function",
                        "function": {
                            "name": "get_timeline_diff",
                            "arguments": json.dumps(
                                {"time_a": "pin:base", "time_b": "pin:current"}
                            ),
                        },
                    }
                ]
            }
        else:
            result = json.loads(messages[0]["content"])
            assert result["ok"]
            assert result["data"]["start"]["id"] == 1
            assert result["data"]["end"]["id"] == 2
            message = {
                "content": json.dumps(
                    {
                        "root_cause": "demo changed from 1 to 2",
                        "confidence_score": 0.8,
                        "evidence_timeline": [
                            {
                                "tool_call_id": "pin-diff",
                                "description": "Recorded package drift",
                            }
                        ],
                    }
                )
            }
        return {"choices": [{"message": message}]}

    monkeypatch.setattr(archaeologist, "completion", completion)
    result = CliRunner().invoke(
        app, ["ask", "What changed since pin:base?", "--repo", str(repo)]
    )
    assert result.exit_code == 0, result.output
    assert "demo changed" in result.output
    assert len(calls) == 2


def test_tui_pin_badges_and_refresh(store: tuple[Path, Path, Path]) -> None:
    path, repo, _ = store
    pin_snapshot(1, path=path)
    pin_snapshot(2, label="current", path=path)
    entries = load_timeline(path, repo).entries
    assert entries[0].pinned and "[PINNED]" in entries[0].label
    assert entries[1].pin_label == "current"
    diff, env = inspect_entry(path, entries[1])
    assert "[pin:current]" in diff and "[pin:current]" in env

    async def scenario() -> None:
        app = ChronosApp(db_path=path, repo=repo)
        async with app.run_test(size=(140, 45)) as pilot:
            for _ in range(3):
                await pilot.pause()
                await app.workers.wait_for_complete()
            labels = [
                str(item.query_one(Label).render()) for item in app.query(TimelineItem)
            ]
            assert any("[pin:current]" in text for text in labels)
            assert "[pin:current]" in str(
                app.query_one("#diff-content", Static).render()
            )
            unpin_snapshot("current", repo=repo, path=path)
            await pilot.press("r")
            for _ in range(3):
                await pilot.pause()
                await app.workers.wait_for_complete()
            assert all("[pin:current]" not in entry.label for entry in app.entries)
            assert "[pin:current]" not in str(
                app.query_one("#diff-content", Static).render()
            )

    asyncio.run(scenario())

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from chronos.cli import app
from chronos.collectors.hook_collector import HookEvent, process_event
from chronos.collectors.shell_collector import ingest_history
from chronos.storage import db as storage
from chronos.storage.db import (
    SCHEMA_VERSION,
    connect,
    initialize_database,
    prune_database,
    search,
)

NOW = datetime(2026, 12, 25, tzinfo=UTC)


@pytest.fixture
def database(tmp_path: Path) -> Path:
    path = initialize_database(tmp_path / "db")
    with connect(path) as db:
        for identifier, timestamp, repo in (
            (1, "2020-01-01T00:00:00Z", "/a"),
            (2, "2021-01-01T00:00:00Z", "/a"),
            (3, "2026-12-24T00:00:00Z", "/a"),
            (4, "2020-01-01T00:00:00Z", "/b"),
            (5, "2021-01-01T00:00:00Z", "/b"),
            (6, "not-a-timestamp", "/c"),
        ):
            db.execute(
                "INSERT INTO snapshots(id,timestamp,repo_path) VALUES (?,?,?)",
                (identifier, timestamp, repo),
            )
            db.execute(
                "INSERT INTO git_commits(id,snapshot_id,sha,message) VALUES (?,?,?,?)",
                (identifier, identifier, str(identifier) * 40, f"commit{identifier}"),
            )
            db.execute(
                "INSERT INTO package_states VALUES (?,?,?,?)",
                (identifier, "pip", f"package{identifier}", "1"),
            )
            db.execute(
                "INSERT INTO timeline_fts(source_type,source_id,commit_message) "
                "VALUES ('git',?,?)",
                (identifier, f"commit{identifier}"),
            )
            db.execute(
                "INSERT INTO timeline_fts(source_type,source_id,package_diff) "
                "VALUES ('packages',?,?)",
                (identifier, f"package{identifier}"),
            )
        db.execute("INSERT INTO snapshot_pins(snapshot_id) VALUES (1)")
        for identifier, timestamp in (
            (1, "2020-01-01T00:00:00Z"),
            (2, "2026-12-23T19:00:00-05:00"),  # Exactly the one-day cutoff.
            (3, "2026-12-24T23:00:00Z"),
            (4, "not-a-timestamp"),
        ):
            db.execute(
                "INSERT INTO shell_events(id,timestamp,cwd,command) VALUES (?,?,?,?)",
                (identifier, timestamp, "/a", f"command{identifier}"),
            )
            db.execute(
                "INSERT INTO hook_events VALUES (?,?)",
                (f"identity{identifier}", identifier),
            )
            db.execute(
                "INSERT INTO history_ingestions VALUES (?,?,?)",
                ("source", f"event{identifier}", identifier),
            )
            db.execute(
                "INSERT INTO timeline_fts(source_type,source_id,shell_command) "
                "VALUES ('shell',?,?)",
                (identifier, f"command{identifier}"),
            )
    return path


def test_atomic_retention_pins_newest_per_repo_and_fts(database: Path) -> None:
    result = prune_database(1, path=database, now=NOW)
    assert result.shell_events == 1
    assert result.snapshots == 2
    assert result.git_commits == 2
    assert result.history_markers == result.hook_markers == 1
    assert result.fts_entries == 5
    assert result.invalid_timestamps == 2
    with connect(database) as db:
        assert [
            row[0] for row in db.execute("SELECT id FROM snapshots ORDER BY id")
        ] == [1, 3, 5, 6]
        assert [
            row[0] for row in db.execute("SELECT id FROM shell_events ORDER BY id")
        ] == [2, 3, 4]
        assert not search(db, "command1")
        assert not search(db, "commit2")
        assert not search(db, "package4")
        assert search(db, "commit1")  # Pinned snapshot evidence survives.
        assert search(db, "command2")
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    again = prune_database(1, path=database, now=NOW)
    assert again.shell_events == again.snapshots == again.fts_entries == 0


def test_keep_zero_still_preserves_pins_and_recent_data(database: Path) -> None:
    result = prune_database(1, path=database, now=NOW, keep_snapshots=0, vacuum=True)
    assert result.snapshots == 3
    assert result.vacuumed
    with connect(database) as db:
        assert {row[0] for row in db.execute("SELECT id FROM snapshots")} == {1, 3, 6}
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert search(db, "commit1")


def test_failure_rolls_back_all_rows_and_watermark(database: Path) -> None:
    with connect(database) as db:
        db.execute(
            "CREATE TRIGGER refuse_prune BEFORE DELETE ON snapshots "
            "BEGIN SELECT RAISE(ABORT, 'test'); END"
        )
        original = "\n".join(db.iterdump())
    with pytest.raises(sqlite3.IntegrityError):
        prune_database(1, path=database, now=NOW)
    with connect(database) as db:
        assert "\n".join(db.iterdump()) == original
        assert not db.execute("SELECT * FROM retention_state").fetchall()


def test_pruned_history_is_not_resurrected_when_file_changes(tmp_path: Path) -> None:
    history = tmp_path / "history"
    history.write_text("#1577836800\necho old\n#1798156800\necho recent\n")
    path = tmp_path / "db"
    assert ingest_history(history, "bash", db_path=path) == 2
    result = prune_database(1, path=path, now=NOW)
    assert result.shell_events == 1
    history.write_text(history.read_text() + "#1798156800\necho later\n")
    assert ingest_history(history, "bash", db_path=path) == 1
    assert ingest_history(history, "bash", db_path=path) == 0
    with connect(path) as db:
        assert {row[0] for row in db.execute("SELECT command FROM shell_events")} == {
            "echo recent",
            "echo later",
        }
    # Requesting a longer retention window must not move the watermark backwards.
    prune_database(1000, path=path, now=NOW)
    expired = HookEvent("late-event", 1577836800, 1577836801, "/a", 0, "git commit")
    assert process_event(expired, db_path=path) is None


def test_missing_old_and_new_schema_require_explicit_initialization(
    tmp_path: Path,
) -> None:
    missing = tmp_path / "missing"
    with pytest.raises(sqlite3.OperationalError):
        prune_database(1, path=missing)
    assert not missing.exists()
    path = initialize_database(tmp_path / "db")
    for version in (3, SCHEMA_VERSION + 1):
        with connect(path) as db:
            db.execute(f"PRAGMA user_version={version}")
        before = path.read_bytes()
        with pytest.raises(ValueError, match="current schema"):
            prune_database(1, path=path)
        assert path.read_bytes() == before


def test_schema_four_upgrade_preserves_existing_data(database: Path) -> None:
    with connect(database) as db:
        db.execute("DROP TABLE snapshot_pins")
        db.execute("DROP TABLE retention_state")
        db.execute("PRAGMA user_version=3")
    initialize_database(database)
    initialize_database(database)
    with connect(database) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert db.execute("SELECT count(*) FROM snapshots").fetchone()[0] == 6
        assert db.execute("SELECT count(*) FROM shell_events").fetchone()[0] == 4
        assert search(db, "command1")


@pytest.mark.parametrize(
    "days,keep",
    [(-1, 1), (float("nan"), 1), (float("inf"), 1), (1e100, 1), (1, -1), (1, 1.5)],
)
def test_invalid_retention_arguments_do_not_modify(
    database: Path, days: float, keep: int
) -> None:
    before = database.read_bytes()
    with pytest.raises(ValueError):
        prune_database(days, keep_snapshots=keep, path=database, now=NOW)
    assert database.read_bytes() == before


def test_vacuum_failure_reports_committed_pruning(
    database: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = sqlite3.connect

    class Connection(sqlite3.Connection):
        def execute(self, sql: str, parameters: tuple = ()) -> sqlite3.Cursor:
            if sql == "VACUUM":
                raise sqlite3.OperationalError("busy")
            return super().execute(sql, parameters)

    def connect_fault(*args: object, **kwargs: object) -> sqlite3.Connection:
        return original(*args, **kwargs, factory=Connection)

    monkeypatch.setattr(storage.sqlite3, "connect", connect_fault)
    result = prune_database(1, path=database, now=NOW, vacuum=True)
    assert result.shell_events == 1
    assert not result.vacuumed
    assert "Pruning committed" in result.warning
    with connect(database) as db:
        assert (
            db.execute("SELECT count(*) FROM shell_events WHERE id=1").fetchone()[0]
            == 0
        )


def test_cli_prune_and_vacuum(database: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHRONOS_DB_PATH", str(database))
    result = CliRunner().invoke(app, ["prune", "--older-than", "30", "--vacuum"])
    assert result.exit_code == 0, result.output
    assert "Removed 1 shell events" in result.output
    assert "VACUUM completed" in result.output

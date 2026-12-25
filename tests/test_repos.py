from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from typer.testing import CliRunner

from chronos.cli import app
from chronos.storage.db import connect, initialize_database, list_repositories


def test_repository_counts_and_nested_attribution(tmp_path: Path) -> None:
    database = initialize_database(tmp_path / "db?name#suffix")
    parent = tmp_path / "repo"
    child = parent / "nested"
    child.mkdir(parents=True)
    missing = tmp_path / "gone"
    with connect(database) as db:
        for identifier, repo, timestamp in [
            (1, parent, "2026-01-01T10:00:00+02:00"),
            (2, parent, "2026-01-01T09:00:00Z"),
            (3, child, "2026-01-02T00:00:00Z"),
            (4, missing, "2026-01-03T00:00:00Z"),
        ]:
            db.execute(
                "INSERT INTO snapshots(id,repo_path,timestamp) VALUES (?,?,?)",
                (identifier, str(repo), timestamp),
            )
        db.execute("INSERT INTO snapshot_pins(snapshot_id) VALUES (1)")
        db.execute("INSERT INTO snapshot_pins(snapshot_id) VALUES (3)")
        for cwd in [
            parent,
            parent / "src",
            child,
            child / "src",
            missing,
            tmp_path / "repo-other",
            "",
            "relative",
            parent / ".." / "outside",
        ]:
            db.execute(
                "INSERT INTO shell_events(timestamp,cwd,command) "
                "VALUES ('now',?,'unused')",
                (str(cwd),),
            )
    before = database.read_bytes()
    summaries = {row.repo_path: row for row in list_repositories(database)}
    assert summaries[str(parent)].snapshots == 2
    assert summaries[str(parent)].pins == 1
    assert summaries[str(parent)].latest_snapshot == "2026-01-01T09:00:00Z"
    assert summaries[str(parent)].shell_events == 2
    assert summaries[str(child)].shell_events == 2
    assert summaries[str(child)].pins == 1
    assert summaries[str(missing)].disk_status == "missing"
    assert summaries[str(missing)].shell_events == 1
    assert summaries[str(parent)].disk_status == "present"
    assert database.read_bytes() == before


def test_missing_and_empty_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "not-created" / "db"
    monkeypatch.setenv("CHRONOS_DB_PATH", str(database))
    result = CliRunner().invoke(app, ["repos"])
    assert result.exit_code == 1
    assert not database.parent.exists()
    initialize_database(database)
    result = CliRunner().invoke(app, ["repos"])
    assert result.exit_code == 0 and "No tracked repositories" in result.stdout


def test_cli_redaction_and_literal_markup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = initialize_database(tmp_path / "db")
    monkeypatch.setenv("CHRONOS_DB_PATH", str(database))
    with connect(database) as db:
        for repo in ["[red]literal[/red]", "TOKEN=private-value"]:
            db.execute(
                "INSERT INTO snapshots(repo_path,timestamp) VALUES (?,'2026-01-01')",
                (repo,),
            )
    result = CliRunner().invoke(app, ["repos"], env={"COLUMNS": "160"})
    assert result.exit_code == 0, result.output
    assert "Tracked repositories" in result.stdout
    assert "[red]literal[/red]" in result.stdout
    assert "private-value" not in result.stdout
    assert "[REDACTED]" in result.stdout


@pytest.mark.parametrize("version", [1, 4, 999])
def test_schema_not_migrated(tmp_path: Path, version: int) -> None:
    database = initialize_database(tmp_path / "db")
    with sqlite3.connect(database) as db:
        db.execute(f"PRAGMA user_version={version}")
        if version == 1:
            db.execute("DROP TABLE snapshot_pins")
    before = database.read_bytes()
    if version == 999:
        with pytest.raises(ValueError, match="newer"):
            list_repositories(database)
    else:
        assert list_repositories(database) == []
    assert database.read_bytes() == before


def test_connection_read_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    database = initialize_database(tmp_path / "db")
    real_connect = sqlite3.connect

    def checked_connect(*args: object, **kwargs: object) -> sqlite3.Connection:
        assert "mode=ro" in str(args[0])
        db = real_connect(*args, **kwargs)
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            db.execute("DELETE FROM snapshots")
        db.rollback()
        return db

    monkeypatch.setattr(sqlite3, "connect", checked_connect)
    assert list_repositories(database) == []

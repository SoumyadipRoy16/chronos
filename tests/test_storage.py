from __future__ import annotations

import sqlite3
import tomllib
from pathlib import Path

import pytest
from typer.testing import CliRunner

from chronos.cli import app
from chronos.storage.db import (
    SCHEMA_VERSION,
    connect,
    get_db_path,
    initialize_database,
    search,
)


def test_schema_and_idempotency(tmp_path: Path) -> None:
    path = initialize_database(tmp_path / "nested/db.sqlite")
    with connect(path) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master")}
        assert {"snapshots", "shell_events", "package_states", "timeline_fts"} <= tables
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        db.execute(
            "INSERT INTO snapshots(timestamp, repo_path) VALUES ('now', '/repo')"
        )
        db.execute("INSERT INTO package_states VALUES (1, 'pip', 'pytest', '8')")
    initialize_database(path)
    with connect(path) as db:
        assert db.execute("SELECT count(*) FROM snapshots").fetchone()[0] == 1
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("INSERT INTO package_states VALUES (999, 'pip', 'x', '1')")
        db.execute("DELETE FROM snapshots")
        assert db.execute("SELECT count(*) FROM package_states").fetchone()[0] == 0


def test_fts(tmp_path: Path) -> None:
    path = initialize_database(tmp_path / "db")
    with connect(path) as db:
        for column, content in [
            ("shell_command", "pytest regression"),
            ("commit_message", "fix regression"),
            ("package_diff", "pytest upgraded"),
        ]:
            db.execute(f"INSERT INTO timeline_fts({column}) VALUES (?)", (content,))
        assert len(search(db, "regression")) == 2
        assert len(search(db, "pytest", limit=1)) == 1
        assert len(search(db, "commit_message:fix")) == 1
        assert search(db, "missing") == []
        assert search(db, " ") == []
        with pytest.raises(ValueError):
            search(db, "pytest", limit=0)


def test_rollback(tmp_path: Path) -> None:
    path = initialize_database(tmp_path / "db")
    with pytest.raises(RuntimeError), connect(path) as db:
        db.execute("INSERT INTO snapshots(timestamp, repo_path) VALUES ('now', '/')")
        raise RuntimeError("abort")
    with connect(path) as db:
        assert db.execute("SELECT count(*) FROM snapshots").fetchone()[0] == 0


def test_init(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CHRONOS_DB_PATH", raising=False)
    assert get_db_path() == tmp_path / ".chronos/chronos.db"
    override = tmp_path / "override/db"
    monkeypatch.setenv("CHRONOS_DB_PATH", str(override))
    runner = CliRunner()
    result = runner.invoke(app, ["init"])
    assert result.exit_code == 0, result.output
    assert override.is_file()
    config = tmp_path / ".chronos/config.toml"
    assert tomllib.loads(config.read_text())["llm"]["model"] == "ollama/llama3.2"
    config.write_text("# custom\n")
    assert runner.invoke(app, ["init"]).exit_code == 0
    assert config.read_text() == "# custom\n"


def test_newer_schema_rejected(tmp_path: Path) -> None:
    path = initialize_database(tmp_path / "db")
    with connect(path) as db:
        db.execute("PRAGMA user_version = 99")
    with pytest.raises(ValueError, match="newer"):
        initialize_database(path)

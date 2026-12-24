"""Storage foundation; collectors redact secrets before persisting content.

Timestamps use UTC ISO-8601 text. The standalone FTS index accepts redacted
shell commands, commit messages, and package diffs from the collectors.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA_VERSION = 3

_SCHEMA = """
CREATE TABLE IF NOT EXISTS hook_events (
    identity TEXT PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES shell_events(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS history_sources (
    source TEXT PRIMARY KEY,
    byte_offset INTEGER NOT NULL,
    digest TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS history_ingestions (
    source TEXT NOT NULL,
    event_key TEXT NOT NULL,
    event_id INTEGER NOT NULL REFERENCES shell_events(id) ON DELETE CASCADE,
    PRIMARY KEY (source, event_key)
);
CREATE TABLE IF NOT EXISTS git_commits (
    id INTEGER PRIMARY KEY,
    snapshot_id INTEGER NOT NULL REFERENCES snapshots(id) ON DELETE CASCADE,
    sha TEXT NOT NULL,
    message TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY,
    timestamp TEXT NOT NULL,
    repo_path TEXT NOT NULL,
    git_commit TEXT,
    git_branch TEXT,
    dirty_files_json TEXT NOT NULL DEFAULT '[]'
        CHECK (json_valid(dirty_files_json)),
    env_fingerprint_json TEXT NOT NULL DEFAULT '{}'
        CHECK (json_valid(env_fingerprint_json))
);
CREATE INDEX IF NOT EXISTS snapshots_timestamp ON snapshots(timestamp);

CREATE TABLE IF NOT EXISTS shell_events (
    id INTEGER PRIMARY KEY,
    timestamp TEXT NOT NULL,
    cwd TEXT NOT NULL,
    command TEXT NOT NULL,
    exit_code INTEGER,
    duration_ms REAL CHECK (duration_ms >= 0)
);
CREATE INDEX IF NOT EXISTS shell_events_timestamp ON shell_events(timestamp);

CREATE TABLE IF NOT EXISTS package_states (
    snapshot_id INTEGER NOT NULL REFERENCES snapshots(id) ON DELETE CASCADE,
    manager TEXT NOT NULL,
    name TEXT NOT NULL,
    version TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, manager, name)
);

CREATE VIRTUAL TABLE IF NOT EXISTS timeline_fts USING fts5(
    source_type UNINDEXED,
    source_id UNINDEXED,
    shell_command,
    commit_message,
    package_diff,
    tokenize = 'unicode61'
);
"""


def get_db_path() -> Path:
    """Resolve the override at call time so isolated environments stay isolated."""
    override = os.environ.get("CHRONOS_DB_PATH")
    return (
        Path(override).expanduser() if override else Path.home() / ".chronos/chronos.db"
    )


@contextmanager
def connect(path: str | Path | None = None) -> Iterator[sqlite3.Connection]:
    """Open a transaction, enforce foreign keys, and always close the connection.

    The parent directory must already exist; call initialize_database first.
    Successful writes commit; exceptions roll back.
    """
    db_path = Path(path).expanduser() if path is not None else get_db_path()
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        with connection:
            yield connection
    finally:
        connection.close()


def initialize_database(path: str | Path | None = None) -> Path:
    """Create the versioned schema atomically without removing existing data."""
    db_path = Path(path).expanduser() if path is not None else get_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with connect(db_path) as connection:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise ValueError(
                f"Database schema {version} is newer than "
                f"supported version {SCHEMA_VERSION}"
            )
        connection.executescript(
            f"BEGIN IMMEDIATE;\n{_SCHEMA}\nPRAGMA user_version = {SCHEMA_VERSION};"
        )
    return db_path


def search(
    connection: sqlite3.Connection, query: str, *, limit: int = 50
) -> list[sqlite3.Row]:
    """Search using SQLite FTS5 syntax and return the best matches first.

    Invalid FTS expressions raise sqlite3.OperationalError. Values are bound,
    never interpolated into SQL.
    """
    if limit < 1:
        raise ValueError("Search limit must be positive")
    if not query.strip():
        return []
    return connection.execute(
        """SELECT rowid, source_type, source_id, shell_command, commit_message,
                  package_diff, rank
           FROM timeline_fts WHERE timeline_fts MATCH ? ORDER BY rank LIMIT ?""",
        (query, limit),
    ).fetchall()

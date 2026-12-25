"""Storage foundation; collectors redact secrets before persisting content.

Timestamps use UTC ISO-8601 text. The standalone FTS index accepts redacted
shell commands, commit messages, and package diffs from the collectors.
"""

from __future__ import annotations

import math
import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

SCHEMA_VERSION = 4

_SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshot_pins (
    snapshot_id INTEGER PRIMARY KEY REFERENCES snapshots(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS retention_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    cutoff TEXT NOT NULL
);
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


@dataclass(frozen=True)
class PruneResult:
    cutoff: str
    shell_events: int
    snapshots: int
    git_commits: int
    history_markers: int
    hook_markers: int
    fts_entries: int
    invalid_timestamps: int
    vacuumed: bool
    warning: str = ""


def _epoch(value: str) -> float | None:
    try:
        timestamp = datetime.fromisoformat(value)
        return (
            timestamp.replace(tzinfo=UTC).timestamp()
            if timestamp.tzinfo is None
            else timestamp.timestamp()
        )
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def event_is_expired(connection: sqlite3.Connection, timestamp: str) -> bool:
    row = connection.execute("SELECT cutoff FROM retention_state WHERE id=1").fetchone()
    if row is None:
        return False
    value, cutoff = _epoch(timestamp), _epoch(row[0])
    return value is not None and cutoff is not None and value < cutoff


def prune_database(
    older_than: float,
    *,
    keep_snapshots: int = 1,
    vacuum: bool = False,
    path: str | Path | None = None,
    now: datetime | None = None,
) -> PruneResult:
    """Atomically remove old evidence; retain pins and newest N snapshots per repo.

    This explicit maintenance operation requires an initialized current schema.
    A fixed ingestion watermark prevents deleted history from being imported again.
    """
    if not math.isfinite(older_than) or older_than < 0:
        raise ValueError("Retention days must be finite and nonnegative")
    if not isinstance(keep_snapshots, int) or keep_snapshots < 0:
        raise ValueError("Keep-snapshots must be a nonnegative integer")
    clock = now or datetime.now(UTC)
    clock = clock.replace(tzinfo=UTC) if clock.tzinfo is None else clock.astimezone(UTC)
    try:
        cutoff = clock - timedelta(days=older_than)
    except OverflowError:
        raise ValueError(
            "Retention period is outside the supported date range"
        ) from None
    database = (
        (Path(path) if path is not None else get_db_path()).expanduser().resolve()
    )
    tables = (
        "shell_events",
        "snapshots",
        "git_commits",
        "history_ingestions",
        "hook_events",
        "timeline_fts",
    )
    with closing(
        sqlite3.connect(database.as_uri() + "?mode=rw", uri=True, timeout=5)
    ) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.create_function("chronos_epoch", 1, _epoch, deterministic=True)
        with db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                raise ValueError(
                    "Prune requires the current schema; run chronos init first"
                )
            before = [
                db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                for table in tables
            ]
            invalid = sum(
                db.execute(
                    f"SELECT count(*) FROM {table} "
                    "WHERE chronos_epoch(timestamp) IS NULL"
                ).fetchone()[0]
                for table in ("snapshots", "shell_events")
            )
            db.execute("CREATE TEMP TABLE expired_snapshots(id INTEGER PRIMARY KEY)")
            db.execute(
                """INSERT INTO expired_snapshots
                   SELECT id FROM snapshots WHERE chronos_epoch(timestamp) < ?
                   AND id NOT IN (SELECT snapshot_id FROM snapshot_pins)
                   AND id NOT IN (
                       SELECT id FROM (
                           SELECT id, ROW_NUMBER() OVER (
                               PARTITION BY repo_path
                               ORDER BY chronos_epoch(timestamp) DESC, id DESC
                           ) AS position FROM snapshots
                       ) WHERE position <= ?
                   )""",
                (cutoff.timestamp(), keep_snapshots),
            )
            # Older schemas did not give git_commits an ON DELETE CASCADE clause.
            db.execute(
                "DELETE FROM git_commits "
                "WHERE snapshot_id IN (SELECT id FROM expired_snapshots)"
            )
            db.execute(
                "DELETE FROM snapshots WHERE id IN (SELECT id FROM expired_snapshots)"
            )
            db.execute(
                "DELETE FROM shell_events WHERE chronos_epoch(timestamp) < ?",
                (cutoff.timestamp(),),
            )
            # Foreign keys remove history/hook markers and package states. FTS5
            # is standalone: explicitly remove dangling entries in the same commit.
            db.execute("""DELETE FROM timeline_fts WHERE
                (source_type='shell' AND NOT EXISTS (
                    SELECT 1 FROM shell_events WHERE id=timeline_fts.source_id)) OR
                (source_type='git' AND NOT EXISTS (
                    SELECT 1 FROM git_commits WHERE id=timeline_fts.source_id)) OR
                (source_type='packages' AND NOT EXISTS (
                    SELECT 1 FROM snapshots WHERE id=timeline_fts.source_id))""")
            db.execute(
                """INSERT INTO retention_state VALUES (1, ?)
                   ON CONFLICT(id) DO UPDATE SET cutoff=excluded.cutoff
                   WHERE chronos_epoch(excluded.cutoff)
                       > chronos_epoch(retention_state.cutoff)""",
                (cutoff.isoformat(),),
            )
            after = [
                db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                for table in tables
            ]
        vacuumed, warning = False, ""
        if vacuum:
            try:
                db.execute("VACUUM")
                vacuumed = True
            except sqlite3.Error:
                warning = (
                    "Pruning committed, but VACUUM failed; "
                    "close other connections and retry."
                )
    removed = [a - b for a, b in zip(before, after, strict=True)]
    return PruneResult(cutoff.isoformat(), *removed, invalid, vacuumed, warning)

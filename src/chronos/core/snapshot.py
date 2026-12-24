"""Collect and persist redacted snapshots and searchable evidence atomically."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from chronos.collectors.env_collector import collect_environment, diff_packages
from chronos.collectors.git_collector import collect_git
from chronos.security.redactor import redact, redact_text
from chronos.storage.db import connect, initialize_database


def take_snapshot(path: Path, *, db_path: Path | None = None) -> int:
    git = collect_git(path)
    environment = collect_environment(Path(git.repo_path))
    repo_path = redact_text(git.repo_path)
    fingerprint = redact(environment.fingerprint)
    packages = {
        redact_text(manager): {
            redact_text(name): redact_text(version) for name, version in entries.items()
        }
        for manager, entries in environment.packages.items()
    }
    fingerprint["package_managers"] = sorted(packages)
    database = initialize_database(db_path)
    with connect(database) as db:
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute(
            "SELECT id FROM snapshots WHERE repo_path = ? ORDER BY id DESC LIMIT 1",
            (repo_path,),
        ).fetchone()
        old: dict[str, dict[str, str]] = {}
        if previous:
            for row in db.execute(
                "SELECT manager, name, version FROM package_states "
                "WHERE snapshot_id = ?",
                (previous[0],),
            ):
                old.setdefault(row["manager"], {})[row["name"]] = row["version"]
        cursor = db.execute(
            """INSERT INTO snapshots(timestamp, repo_path, git_commit, git_branch,
                    dirty_files_json, env_fingerprint_json)
                VALUES (?, ?, ?, ?, ?, ?)""",
            (
                datetime.now(UTC).isoformat(),
                repo_path,
                redact(git.commit),
                redact(git.branch),
                json.dumps(redact(git.dirty_files)),
                json.dumps(fingerprint),
            ),
        )
        snapshot_id = cursor.lastrowid
        assert snapshot_id is not None
        db.executemany(
            "INSERT INTO package_states VALUES (?, ?, ?, ?)",
            [
                (snapshot_id, manager, name, version)
                for manager, entries in packages.items()
                for name, version in entries.items()
            ],
        )
        for sha, message in git.commits:
            safe_message = redact_text(message)
            cursor = db.execute(
                "INSERT INTO git_commits(snapshot_id, sha, message) VALUES (?, ?, ?)",
                (snapshot_id, redact_text(sha), safe_message),
            )
            db.execute(
                """INSERT INTO timeline_fts(source_type, source_id, commit_message)
                   VALUES ('git', ?, ?)""",
                (cursor.lastrowid, safe_message),
            )
        # An unavailable package manager is unknown, not an empty installation.
        observed_old = {key: value for key, value in old.items() if key in packages}
        changes = diff_packages(observed_old, packages)
        if any(changes.values()):
            db.execute(
                """INSERT INTO timeline_fts(source_type, source_id, package_diff)
                   VALUES ('packages', ?, ?)""",
                (snapshot_id, json.dumps(changes)),
            )
    return snapshot_id

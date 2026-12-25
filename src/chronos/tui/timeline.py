"""Read-only timeline loading and inspector data, independent of Textual."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

from chronos.agent.tools import InvestigationTools
from chronos.collectors.env_collector import LOCKFILES
from chronos.core.differ import _stored_time, compare_timeline, valid_digest
from chronos.security.redactor import redact_text
from chronos.storage.db import SCHEMA_VERSION, read_pins


@dataclass(frozen=True)
class TimelineEntry:
    key: str
    kind: Literal["snapshot", "commit", "failure"]
    timestamp: datetime
    label: str
    repo: Path | None
    snapshot_id: int | None
    event_id: int | None = None
    sha: str | None = None
    pinned: bool = False
    pin_label: str | None = None


@dataclass(frozen=True)
class TimelineData:
    entries: list[TimelineEntry]
    note: str = ""


def _in_repo(cwd: str, repo: Path) -> bool:
    return Path(cwd).is_absolute() and Path(os.path.abspath(cwd)).is_relative_to(repo)


def load_timeline(database: Path, repo: Path | None = None) -> TimelineData:
    if not database.is_file():
        return TimelineData(
            [], "No database yet. Run chronos init, then snapshot or ingest."
        )
    entries: list[TimelineEntry] = []
    with closing(
        sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        if db.execute("PRAGMA user_version").fetchone()[0] > SCHEMA_VERSION:
            raise ValueError("Database schema is newer than this Chronos version")
        snapshots = sorted(
            [
                row
                for row in db.execute("SELECT * FROM snapshots")
                if repo is None or row["repo_path"] == str(repo)
            ],
            key=lambda row: (_stored_time(row["timestamp"]), row["id"]),
        )
        pins = {row["snapshot_id"]: row for row in read_pins(db, repo)}
        commits: dict[int, list[sqlite3.Row]] = {}
        for row in db.execute("SELECT * FROM git_commits ORDER BY id"):
            commits.setdefault(row["snapshot_id"], []).append(row)
        seen: set[tuple[str, str]] = set()
        for row in snapshots:
            timestamp = _stored_time(row["timestamp"])
            path = (
                Path(row["repo_path"]) if Path(row["repo_path"]).is_absolute() else None
            )
            identifier = row["id"]
            pin = pins.get(identifier)
            pin_label = (
                redact_text(pin["label"]) if pin is not None and pin["label"] else None
            )
            badge = (
                (f" [pin:{pin_label}]" if pin_label else " [PINNED]")
                if pin is not None
                else ""
            )
            entries.append(
                TimelineEntry(
                    f"snapshot:{identifier}",
                    "snapshot",
                    timestamp,
                    f"Snapshot #{identifier} · "
                    f"{redact_text(row['git_branch'] or 'detached')}{badge}",
                    path,
                    identifier,
                    pinned=pin is not None,
                    pin_label=pin_label,
                )
            )
            for commit in commits.get(identifier, []):
                identity = (row["repo_path"], commit["sha"])
                if identity in seen:
                    continue
                seen.add(identity)
                message = redact_text(commit["message"] or "(no message)")
                entries.append(
                    TimelineEntry(
                        f"commit:{commit['id']}",
                        "commit",
                        timestamp,
                        f"Git {redact_text(commit['sha'][:10])} · "
                        f"{message.splitlines()[0]}",
                        path,
                        identifier,
                        sha=commit["sha"],
                    )
                )
        for row in db.execute("SELECT * FROM shell_events WHERE exit_code != 0"):
            if repo and row["cwd"] and not _in_repo(row["cwd"], repo):
                continue
            timestamp = _stored_time(row["timestamp"])
            candidates = [
                item
                for item in snapshots
                if _stored_time(item["timestamp"]) <= timestamp
                and (not row["cwd"] or _in_repo(row["cwd"], Path(item["repo_path"])))
            ]
            # Unknown-cwd history must not be assigned to an arbitrary repository.
            baseline = candidates[-1] if row["cwd"] and candidates else None
            path = repo or (Path(baseline["repo_path"]) if baseline else None)
            entries.append(
                TimelineEntry(
                    f"failure:{row['id']}",
                    "failure",
                    timestamp,
                    f"Failed ({row['exit_code']}) · "
                    f"{redact_text(row['command'])[:120]}",
                    path,
                    baseline["id"] if baseline else None,
                    event_id=row["id"],
                )
            )
    entries.sort(
        key=lambda entry: (
            entry.timestamp,
            {"snapshot": 0, "commit": 1, "failure": 2}[entry.kind],
            entry.key,
        )
    )
    note = (
        "Git entries use their first recorded observation time. "
        "R refreshes the timeline."
    )
    if len(entries) > 500:
        note = "Showing the latest 500 entries. " + note
    if not entries:
        note = (
            "No timeline entries. "
            "Capture a snapshot or enable a shell hook, then press R."
        )
    return TimelineData(entries[-500:], note)


def inspect_entry(database: Path, entry: TimelineEntry) -> tuple[str, str]:
    heading = f"{entry.label}\n{entry.timestamp.isoformat()}\n"
    if entry.repo:
        heading += f"Repository: {redact_text(str(entry.repo))}\n"
    diff_text, env_text = heading, ""
    with closing(
        sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.row_factory = sqlite3.Row
        if entry.event_id is not None:
            event = db.execute(
                "SELECT * FROM shell_events WHERE id=?", (entry.event_id,)
            ).fetchone()
            if event:
                diff_text += (
                    f"\nCommand: {redact_text(event['command'])}\n"
                    f"Exit: {event['exit_code']}\n"
                    f"Cwd: {redact_text(event['cwd']) or 'Unknown'}\n"
                    f"Duration: {event['duration_ms']} ms\n"
                )
        current = db.execute(
            "SELECT * FROM snapshots WHERE id=?", (entry.snapshot_id,)
        ).fetchone()
        if current:
            fingerprint = json.loads(current["env_fingerprint_json"])
            env_text = f"Recorded environment · snapshot #{current['id']}\n"
            if entry.pinned:
                env_text = entry.label + "\n" + env_text
            if entry.kind == "commit":
                env_text += (
                    "Observed with this snapshot, not necessarily at commit creation.\n"
                )
            for row in db.execute(
                "SELECT manager,name,version FROM package_states "
                "WHERE snapshot_id=? ORDER BY manager,name",
                (current["id"],),
            ):
                env_text += (
                    redact_text(f"{row['manager']}/{row['name']}: {row['version']}")
                    + "\n"
                )
            env_text += "\nRuntime versions:\n" + "\n".join(
                redact_text(f"{key}: {value}")
                for key, value in fingerprint.get("versions", {}).items()
            )
            env_text += "\n\nEnvironment keys (values not captured):\n" + "\n".join(
                redact_text(key) for key in fingerprint.get("env_keys", [])
            )
            lockfiles = fingerprint.get("lockfiles")
            env_text += "\n\nLockfiles / manifests (SHA-256):\n"
            for name in LOCKFILES:
                if not isinstance(lockfiles, dict) or name not in lockfiles:
                    value = "Unobserved"
                elif lockfiles[name] is None:
                    value = "Absent"
                else:
                    value = (
                        lockfiles[name]
                        if valid_digest(lockfiles[name])
                        else "Unobserved"
                    )
                env_text += f"{name}: {value}\n"
            containers = fingerprint.get("containers")
            env_text += "\nRunning Docker containers (configured daemon):\n"
            if isinstance(containers, dict):
                env_text += (
                    "\n".join(
                        redact_text(f"{name}: {image}")
                        for name, image in sorted(containers.items())
                    )
                    or "None running"
                )
            else:
                env_text += "Unobserved / unavailable"
            earlier = [
                row
                for row in db.execute(
                    "SELECT * FROM snapshots WHERE repo_path=?", (current["repo_path"],)
                )
                if (_stored_time(row["timestamp"]), row["id"])
                < (_stored_time(current["timestamp"]), current["id"])
            ]
            previous = (
                max(
                    earlier, key=lambda row: (_stored_time(row["timestamp"]), row["id"])
                )
                if earlier
                else None
            )
        else:
            previous = None
    if current and previous:
        comparison = compare_timeline(previous["id"], current["id"], db_path=database)
        diff_text += f"\nSnapshot comparison #{previous['id']} → #{current['id']}\n"
        diff_text += (
            comparison.code.stat or comparison.code.note or "No committed code changes."
        )
        for commit in comparison.code.commits:
            diff_text += f"\n{commit.sha[:10]} {commit.message}"
        env_text += f"\n\nChanges from snapshot #{previous['id']}:\n"
        for change in comparison.environment.packages:
            env_text += (
                f"{change.manager}/{change.name}: "
                f"{change.before or 'absent'} → "
                f"{change.after or 'absent'} ({change.kind})\n"
            )
        for change in comparison.environment.versions:
            env_text += f"{change.name}: {change.before} → {change.after}\n"
        for label, changes in (
            ("SHA-256", comparison.environment.lockfiles),
            ("Docker image", comparison.environment.containers),
        ):
            for change in changes:
                env_text += (
                    f"{label}: {change.name}: {change.before or 'absent'} → "
                    f"{change.after or 'absent'} ({change.kind})\n"
                )
        env_text += "\n" + "\n".join(comparison.environment.notes)
        env_text += "\nAdded keys: " + ", ".join(comparison.environment.env_keys_added)
        env_text += "\nRemoved keys: " + ", ".join(
            comparison.environment.env_keys_removed
        )
        if comparison.environment.unavailable_managers:
            env_text += "\nUnavailable managers: " + ", ".join(
                comparison.environment.unavailable_managers
            )
        diff_text += "\n" + "\n".join(comparison.notes)
    elif current:
        diff_text += "\nFirst recorded snapshot; no earlier snapshot to compare."
    else:
        diff_text += "\nNo attributable snapshot at or before this event."
        env_text = "Environment unavailable for this event."
    if entry.kind == "commit" and entry.sha and entry.repo:
        try:
            commit = InvestigationTools(
                db_path=database, repo=entry.repo
            ).inspect_git_commit(entry.sha)
            diff_text = heading + "\n" + commit["message"] + "\n" + commit["stat"]
        except (OSError, ValueError, subprocess.SubprocessError):
            diff_text += "\nCommit object unavailable locally."
    return diff_text[:50000], env_text[:50000]

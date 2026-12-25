"""Read-only, snapshot-backed timeline comparisons."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from chronos.collectors.env_collector import LOCKFILES
from chronos.security.redactor import REDACTED, redact_text
from chronos.storage.db import SCHEMA_VERSION, get_db_path, resolve_pin_id


class SnapshotPoint(BaseModel):
    id: int
    timestamp: datetime
    repo_path: str
    git_commit: str | None
    git_branch: str | None
    dirty_files: list[str] = Field(default_factory=list)


class CommitChange(BaseModel):
    sha: str
    message: str


class CodeDiff(BaseModel):
    available: bool = False
    stat: str = ""
    commits: list[CommitChange] = Field(default_factory=list)
    note: str | None = None


class ShellCommand(BaseModel):
    id: int
    timestamp: datetime
    cwd: str
    command: str
    exit_code: int | None
    duration_ms: float | None
    failed: bool


class PackageChange(BaseModel):
    manager: str
    name: str
    kind: Literal["added", "removed", "changed"]
    before: str | None = None
    after: str | None = None


class ValueChange(BaseModel):
    name: str
    before: str | None = None
    after: str | None = None


class ArtifactChange(ValueChange):
    kind: Literal["added", "removed", "changed"]


class EnvironmentDiff(BaseModel):
    packages: list[PackageChange] = Field(default_factory=list)
    unavailable_managers: list[str] = Field(default_factory=list)
    lockfiles: list[ArtifactChange] = Field(default_factory=list)
    containers: list[ArtifactChange] = Field(default_factory=list)
    unavailable_lockfiles: list[str] = Field(default_factory=list)
    containers_available: bool = False
    env_keys_added: list[str] = Field(default_factory=list)
    env_keys_removed: list[str] = Field(default_factory=list)
    versions: list[ValueChange] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class TimelineDiff(BaseModel):
    start: SnapshotPoint
    end: SnapshotPoint
    window_start: datetime
    window_end: datetime
    code: CodeDiff
    shell_commands: list[ShellCommand]
    environment: EnvironmentDiff
    notes: list[str] = Field(default_factory=list)


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _stored_time(value: str) -> datetime:
    try:
        return _utc(datetime.fromisoformat(value))
    except ValueError:
        raise ValueError("Stored timestamp is not a valid ISO-8601 date") from None


def _time_reference(value: str, now: datetime) -> datetime:
    normalized = value.strip().lower()
    if normalized == "now":
        return now
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if normalized in {"yesterday", "today"}:
        return midnight - timedelta(days=normalized == "yesterday")
    relative = re.fullmatch(r"(\d+)\s+(minute|hour|day)s?\s+ago", normalized)
    if relative:
        return now - timedelta(**{relative[2] + "s": int(relative[1])})
    try:
        return _utc(datetime.fromisoformat(value))
    except ValueError:
        raise ValueError(
            "Use a snapshot ID, pin:<label>, recorded commit hash, ISO-8601 timestamp, "
            "'now', 'today', 'yesterday', or 'N hours/days ago'"
        ) from None


def _point(row: sqlite3.Row) -> SnapshotPoint:
    return SnapshotPoint(
        id=row["id"],
        timestamp=_stored_time(row["timestamp"]),
        repo_path=redact_text(row["repo_path"]),
        git_commit=redact_text(row["git_commit"]) if row["git_commit"] else None,
        git_branch=redact_text(row["git_branch"]) if row["git_branch"] else None,
        dirty_files=[redact_text(item) for item in json.loads(row["dirty_files_json"])],
    )


def _resolve(
    reference: str | int | datetime, rows: list[sqlite3.Row], now: datetime
) -> tuple[sqlite3.Row, datetime]:
    value = str(reference).strip()
    if isinstance(reference, int) or value.isdecimal() or value.startswith("snapshot:"):
        try:
            identifier = int(value.removeprefix("snapshot:"))
        except ValueError:
            raise ValueError("Snapshot IDs must be positive integers") from None
        candidates = [row for row in rows if row["id"] == identifier]
        if not candidates:
            raise ValueError("Snapshot ID was not found in the selected repository")
    elif value.startswith("commit:") or re.fullmatch(r"[0-9a-fA-F]{7,64}", value):
        prefix = value.removeprefix("commit:").lower()
        if not re.fullmatch(r"[0-9a-f]{7,64}", prefix):
            raise ValueError("Commit hashes must contain 7–64 hexadecimal characters")
        candidates = [
            row
            for row in rows
            if row["git_commit"] and row["git_commit"].lower().startswith(prefix)
        ]
        if not candidates:
            raise ValueError(
                "No snapshot records this commit; collect a snapshot first"
            )
        if len({row["git_commit"] for row in candidates}) > 1:
            raise ValueError("Commit prefix is ambiguous; use a longer hash")
    else:
        target = (
            _utc(reference)
            if isinstance(reference, datetime)
            else _time_reference(value, now)
        )
        candidates = [row for row in rows if _stored_time(row["timestamp"]) <= target]
        if not candidates:
            raise ValueError("No snapshot exists at or before the requested time")
        return max(
            candidates, key=lambda row: (_stored_time(row["timestamp"]), row["id"])
        ), target
    chosen = max(
        candidates, key=lambda row: (_stored_time(row["timestamp"]), row["id"])
    )
    return chosen, _stored_time(chosen["timestamp"])


def _git_diff(start: SnapshotPoint, end: SnapshotPoint, repo: str) -> CodeDiff:
    before, after = start.git_commit, end.git_commit
    if not before or not after:
        return CodeDiff(note="Code comparison unavailable: an endpoint has no commit.")
    if not all(
        re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", sha) for sha in (before, after)
    ):
        return CodeDiff(note="Code comparison unavailable: invalid stored commit hash.")
    if before == after:
        return CodeDiff(available=True)

    def git(*args: str) -> str:
        result = subprocess.run(
            ["git", "--no-pager", "-c", "core.fsmonitor=false", "-C", repo, *args],
            capture_output=True,
            text=True,
            timeout=20,
            check=True,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_PAGER": "cat"},
        )
        return result.stdout

    try:
        stat = git(
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--no-color",
            "--stat",
            before,
            after,
            "--",
        )
        log = git(
            "log", "--no-color", "--format=%H%x00%B%x00", f"{before}..{after}", "--"
        )
    except (OSError, subprocess.SubprocessError):
        return CodeDiff(
            note=(
                "Code comparison unavailable: "
                "repository or commit objects cannot be read."
            )
        )
    parts = log.split("\0")
    commits = [
        CommitChange(
            sha=parts[index].strip(), message=redact_text(parts[index + 1].strip())
        )
        for index in range(0, len(parts) - 1, 2)
    ]
    return CodeDiff(
        available=True,
        stat="\n".join(redact_text(line) for line in stat.splitlines()),
        commits=commits,
    )


def _packages(db: sqlite3.Connection, snapshot_id: int) -> dict[str, dict[str, str]]:
    packages: dict[str, dict[str, str]] = {}
    for row in db.execute(
        "SELECT manager, name, version FROM package_states WHERE snapshot_id=?",
        (snapshot_id,),
    ):
        packages.setdefault(row["manager"], {})[row["name"]] = row["version"]
    return packages


def _manager_observed(
    manager: str, fingerprint: dict[str, Any], packages: dict[str, dict[str, str]]
) -> bool:
    unavailable = fingerprint.get("unavailable", [])
    if manager in unavailable or f"{manager} packages" in unavailable:
        return False
    if "package_managers" in fingerprint:
        return manager in fingerprint["package_managers"]
    # Legacy snapshots cannot distinguish empty from unobserved optional managers.
    return manager == "pip" or manager in packages


def _artifact_change(
    name: str, before: str | None, after: str | None
) -> ArtifactChange:
    return ArtifactChange(
        name=redact_text(name),
        before=redact_text(before) if before is not None else None,
        after=redact_text(after) if after is not None else None,
        kind="added" if before is None else "removed" if after is None else "changed",
    )


def valid_digest(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _artifact_drift(
    old: dict[str, Any], new: dict[str, Any], result: EnvironmentDiff
) -> None:
    left, right = old.get("lockfiles"), new.get("lockfiles")
    for name in LOCKFILES:
        if (
            not isinstance(left, dict)
            or not isinstance(right, dict)
            or name not in left
            or name not in right
            or (left[name] is not None and not valid_digest(left[name]))
            or (right[name] is not None and not valid_digest(right[name]))
        ):
            result.unavailable_lockfiles.append(name)
            continue
        if left[name] != right[name]:
            result.lockfiles.append(_artifact_change(name, left[name], right[name]))
    if result.unavailable_lockfiles:
        result.notes.append(
            "Lockfile comparison unavailable for unobserved files: "
            + ", ".join(result.unavailable_lockfiles)
        )
    a, b = old.get("containers"), new.get("containers")
    if not all(
        isinstance(value, dict)
        and all(
            isinstance(name, str)
            and name
            and redact_text(name) != REDACTED
            and isinstance(image, str)
            and image
            for name, image in value.items()
        )
        for value in (a, b)
    ):
        result.notes.append("Docker comparison unavailable for an endpoint.")
        return
    result.containers_available = True
    for name in sorted(a.keys() | b.keys()):
        before, after = a.get(name), b.get(name)
        if any(
            value is not None and redact_text(value) == REDACTED
            for value in (before, after)
        ):
            result.notes.append(
                f"Docker image comparison redacted: {redact_text(name)}"
            )
            continue
        if before != after:
            result.containers.append(_artifact_change(name, before, after))


def _environment(
    db: sqlite3.Connection, start: sqlite3.Row, end: sqlite3.Row
) -> EnvironmentDiff:
    before, after = _packages(db, start["id"]), _packages(db, end["id"])
    old = json.loads(start["env_fingerprint_json"])
    new = json.loads(end["env_fingerprint_json"])
    if not isinstance(old, dict) or not isinstance(new, dict):
        raise ValueError("Stored environment fingerprint must be an object")
    result = EnvironmentDiff(
        notes=[
            "Environment values were not collected; "
            "only key additions/removals can be detected."
        ]
    )
    for manager in sorted(before.keys() | after.keys()):
        if not (
            _manager_observed(manager, old, before)
            and _manager_observed(manager, new, after)
        ):
            result.unavailable_managers.append(redact_text(manager))
            continue
        left, right = before.get(manager, {}), after.get(manager, {})
        for name in sorted(left.keys() | right.keys()):
            a, b = left.get(name), right.get(name)
            if a != b:
                result.packages.append(
                    PackageChange(
                        manager=redact_text(manager),
                        name=redact_text(name),
                        kind="added"
                        if a is None
                        else "removed"
                        if b is None
                        else "changed",
                        before=redact_text(a) if a is not None else None,
                        after=redact_text(b) if b is not None else None,
                    )
                )
    if "env_keys" in old and "env_keys" in new:
        a_keys, b_keys = set(old["env_keys"]), set(new["env_keys"])
        result.env_keys_added = sorted(redact_text(key) for key in b_keys - a_keys)
        result.env_keys_removed = sorted(redact_text(key) for key in a_keys - b_keys)
        if REDACTED in a_keys | b_keys:
            result.notes.append(
                "Redacted environment key names cannot be distinguished."
            )
    else:
        result.notes.append("Environment key comparison unavailable for an endpoint.")
    a_versions, b_versions = old.get("versions", {}), new.get("versions", {})
    for name in sorted(a_versions.keys() & b_versions.keys()):
        if a_versions[name] != b_versions[name]:
            result.versions.append(
                ValueChange(
                    name=name,
                    before=redact_text(str(a_versions[name])),
                    after=redact_text(str(b_versions[name])),
                )
            )
    _artifact_drift(old, new, result)
    return result


def compare_timeline(
    start: str | int | datetime,
    end: str | int | datetime,
    *,
    repo: Path | None = None,
    db_path: Path | None = None,
    now: datetime | None = None,
    include_unknown_cwd: bool = True,
) -> TimelineDiff:
    """Compare recorded states and shell evidence in the interval (start, end].

    Naive timestamps are UTC. Hashes choose the latest snapshot recording that
    hash. Timestamp windows retain their requested times even when snapshots are
    older. Unknown-cwd shell events are included and explicitly marked unscoped.
    Set include_unknown_cwd=False for strict, resolved-path repository scoping.
    """
    database = (db_path or get_db_path()).expanduser().resolve()
    if not database.is_file():
        raise ValueError(
            "No Chronos database found; run 'chronos init' and collect snapshots"
        )
    clock = _utc(now or datetime.now(UTC))
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        if db.execute("PRAGMA user_version").fetchone()[0] > SCHEMA_VERSION:
            raise ValueError("Database schema is newer than this Chronos version")
        # Resolve the starting pin before repository inference. A label shared by
        # repositories requires --repo; never silently choose the newest match.
        if isinstance(start, str) and start.startswith("pin:"):
            start = resolve_pin_id(db, start[4:], repo)
        rows = db.execute("SELECT * FROM snapshots").fetchall()
        if not rows:
            raise ValueError("No snapshots found; run 'chronos snapshot' first")
        if repo is not None:
            rows = [
                row
                for row in rows
                if row["repo_path"] == str(repo.expanduser().resolve())
            ]
            if not rows:
                raise ValueError("No snapshots found for the selected repository")
        elif len({row["repo_path"] for row in rows}) > 1:
            # Explicit IDs can establish the repository without an extra flag.
            value = str(start).removeprefix("snapshot:")
            match = next((row for row in rows if value == str(row["id"])), None)
            if match is None:
                raise ValueError(
                    "Multiple repositories recorded; select one with --repo"
                )
            rows = [row for row in rows if row["repo_path"] == match["repo_path"]]
        if isinstance(end, str) and end.startswith("pin:"):
            end = resolve_pin_id(db, end[4:], Path(rows[0]["repo_path"]))
        a, lower = _resolve(start, rows, clock)
        b, upper = _resolve(end, rows, clock)
        if lower > upper:
            raise ValueError("The start must not be later than the end")
        first, last = _point(a), _point(b)
        environment = _environment(db, a, b)
        commands: list[ShellCommand] = []
        root = Path(a["repo_path"])
        for row in db.execute("SELECT * FROM shell_events"):
            timestamp = _stored_time(row["timestamp"])
            if not lower < timestamp <= upper:
                continue
            cwd = row["cwd"]
            if not include_unknown_cwd and (
                not cwd
                or not Path(cwd).is_absolute()
                or not Path(cwd).resolve().is_relative_to(root)
            ):
                continue
            if cwd and (
                not Path(cwd).is_absolute()
                or not Path(os.path.abspath(cwd)).is_relative_to(root)
            ):
                continue
            commands.append(
                ShellCommand(
                    id=row["id"],
                    timestamp=timestamp,
                    cwd=redact_text(cwd),
                    command=redact_text(row["command"]),
                    exit_code=row["exit_code"],
                    duration_ms=row["duration_ms"],
                    failed=row["exit_code"] is not None and row["exit_code"] != 0,
                )
            )
        commands.sort(key=lambda event: (event.timestamp, event.id))
    notes = []
    if any(not command.cwd for command in commands):
        notes.append(
            "Shell events with unknown cwd are included; "
            "repository attribution is unknown."
        )
    if first.timestamp != lower or last.timestamp != upper:
        notes.append(
            "Code and environment use the latest snapshots "
            "at or before the requested times."
        )
    if first.dirty_files or last.dirty_files:
        notes.append(
            "Uncommitted file contents were not captured; "
            "code diff compares committed trees only."
        )
    return TimelineDiff(
        start=first,
        end=last,
        window_start=lower,
        window_end=upper,
        code=_git_diff(first, last, a["repo_path"]),
        shell_commands=commands,
        environment=environment,
        notes=notes,
    )

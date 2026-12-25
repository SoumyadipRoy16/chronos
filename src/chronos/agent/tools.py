"""Allowlisted, repository-scoped, read-only investigation tools."""

from __future__ import annotations

import fnmatch
import json
import os
import re
import sqlite3
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from chronos.core.differ import _stored_time, _time_reference, compare_timeline
from chronos.security.redactor import redact, redact_text
from chronos.storage.db import SCHEMA_VERSION, get_db_path, read_pins


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SearchArguments(Arguments):
    query: str = Field(min_length=1, max_length=500)
    start_time: str | None = None
    end_time: str | None = None


class DiffArguments(Arguments):
    time_a: str = Field(min_length=1, max_length=100)
    time_b: str = Field(min_length=1, max_length=100)


class CommitArguments(Arguments):
    sha: str = Field(pattern=r"^[a-fA-F0-9]{7,64}$")


class SuccessArguments(Arguments):
    command_pattern: str = Field(min_length=1, max_length=500)


TOOL_ARGUMENTS: dict[str, type[Arguments]] = {
    "search_shell_history": SearchArguments,
    "get_timeline_diff": DiffArguments,
    "inspect_git_commit": CommitArguments,
    "find_last_successful_command": SuccessArguments,
}
_DESCRIPTIONS = {
    "search_shell_history": (
        "Search recorded shell commands using FTS5 syntax, optionally in the "
        "(start_time, end_time] window. Times accept ISO-8601 and relative dates."
    ),
    "get_timeline_diff": (
        "Compare snapshots by ID, pin:<label>, commit hash or time; includes code, "
        "shell evidence and environment drift."
    ),
    "inspect_git_commit": "Read a commit message and diff statistics by SHA.",
    "find_last_successful_command": (
        "Find the newest recorded exit-code-zero command matching a case-sensitive "
        "glob, e.g. pytest*. Unknown exit codes are not successes."
    ),
}
TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": name,
            "description": _DESCRIPTIONS[name],
            "parameters": arguments.model_json_schema(),
        },
    }
    for name, arguments in TOOL_ARGUMENTS.items()
]


class InvestigationTools:
    def __init__(
        self, *, db_path: Path | None = None, repo: Path | None = None
    ) -> None:
        self.db_path = (db_path or get_db_path()).expanduser().resolve()
        self.repo = repo.expanduser().resolve() if repo else None
        self.now = datetime.now(UTC)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        if not self.db_path.is_file():
            raise ValueError("No Chronos database found; run chronos init first")
        db = sqlite3.connect(self.db_path.as_uri() + "?mode=ro", uri=True)
        db.row_factory = sqlite3.Row
        try:
            if db.execute("PRAGMA user_version").fetchone()[0] > SCHEMA_VERSION:
                raise ValueError("Database schema is newer than this Chronos version")
            yield db
        finally:
            db.close()

    def context(self) -> dict[str, Any]:
        """Select a repository and provide bounded metadata for planning tool calls."""
        with self._connect() as db:
            repositories = [
                row[0] for row in db.execute("SELECT DISTINCT repo_path FROM snapshots")
            ]
            if self.repo is None:
                if len(repositories) > 1:
                    raise ValueError("Multiple repositories recorded; choose --repo")
                if repositories:
                    if not Path(repositories[0]).is_absolute():
                        raise ValueError(
                            "Recorded repository path is unavailable; choose --repo"
                        )
                    self.repo = Path(repositories[0])
            rows = db.execute(
                "SELECT id,timestamp,git_commit FROM snapshots WHERE repo_path=? "
                "ORDER BY julianday(timestamp) DESC,id DESC LIMIT 10",
                (str(self.repo),),
            ).fetchall()
            pins = read_pins(db, self.repo)
        return {
            "pins": [redact(dict(row)) for row in pins[:100]],
            "pins_truncated": len(pins) > 100,
            "now_utc": self.now.isoformat(),
            "repository": redact_text(str(self.repo)) if self.repo else None,
            "recent_snapshots": [redact(dict(row)) for row in rows],
            "notes": (
                "History cwd and exit codes may be unknown. "
                "Environment values were not captured."
            ),
        }

    def _in_scope(self, cwd: str) -> bool:
        return (
            not cwd
            or self.repo is None
            or (
                Path(cwd).is_absolute()
                and Path(os.path.abspath(cwd)).is_relative_to(self.repo)
            )
        )

    @staticmethod
    def _event(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "timestamp": redact_text(row["timestamp"]),
            "cwd": redact_text(row["cwd"]) or None,
            "command": redact_text(row["command"]),
            "exit_code": row["exit_code"],
            "duration_ms": row["duration_ms"],
            "repository_attribution": "known" if row["cwd"] else "unknown",
        }

    def search_shell_history(
        self, query: str, start_time: str | None = None, end_time: str | None = None
    ) -> dict[str, Any]:
        lower = _time_reference(start_time, self.now) if start_time else None
        upper = _time_reference(end_time, self.now) if end_time else None
        if lower and upper and lower > upper:
            raise ValueError("Start time must not be later than end time")
        events: list[dict[str, Any]] = []
        with self._connect() as db:
            rows = db.execute(
                "SELECT DISTINCT s.* FROM shell_events s JOIN timeline_fts f "
                "ON f.source_id=s.id WHERE timeline_fts MATCH ? "
                "AND f.source_type='shell' "
                "ORDER BY julianday(s.timestamp) DESC,s.id DESC",
                (query,),
            )
            for row in rows:
                timestamp = _stored_time(row["timestamp"])
                if (lower and timestamp <= lower) or (upper and timestamp > upper):
                    continue
                if self._in_scope(row["cwd"]):
                    events.append(self._event(row))
                    if len(events) > 50:
                        break
        return {"events": events[:50], "truncated": len(events) > 50}

    def get_timeline_diff(self, time_a: str, time_b: str) -> dict[str, Any]:
        return compare_timeline(
            time_a,
            time_b,
            repo=self.repo,
            db_path=self.db_path,
            now=self.now,
        ).model_dump(mode="json")

    def inspect_git_commit(self, sha: str) -> dict[str, Any]:
        if not re.fullmatch(r"[a-fA-F0-9]{7,64}", sha):
            raise ValueError("A hexadecimal commit hash is required")
        if self.repo is None:
            raise ValueError("Select a repository with --repo")

        def git(*args: str) -> str:
            return subprocess.run(
                [
                    "git",
                    "--no-pager",
                    "-c",
                    "core.fsmonitor=false",
                    "-C",
                    str(self.repo),
                    *args,
                ],
                capture_output=True,
                text=True,
                check=True,
                timeout=20,
                env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_PAGER": "cat"},
            ).stdout

        resolved = git("rev-parse", "--verify", f"{sha}^{{commit}}").strip()
        message = git("show", "-s", "--format=%B", resolved, "--").strip()
        stat = git(
            "show",
            "--format=",
            "--stat",
            "--no-ext-diff",
            "--no-textconv",
            "--no-color",
            resolved,
            "--",
        )
        return {
            "sha": resolved,
            "message": redact_text(message),
            "stat": "\n".join(redact_text(line) for line in stat.splitlines()),
        }

    def find_last_successful_command(self, command_pattern: str) -> dict[str, Any]:
        with self._connect() as db:
            for row in db.execute(
                "SELECT * FROM shell_events WHERE exit_code=0 "
                "ORDER BY julianday(timestamp) DESC,id DESC"
            ):
                if self._in_scope(row["cwd"]) and fnmatch.fnmatchcase(
                    row["command"], command_pattern
                ):
                    return {"event": self._event(row)}
        return {"event": None}

    def dispatch(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Validate before dispatch; never accept SQL, paths or executable commands."""
        if name not in TOOL_ARGUMENTS:
            raise ValueError("Unknown investigation tool")
        validated = TOOL_ARGUMENTS[name].model_validate(arguments).model_dump()
        handlers = {
            "search_shell_history": self.search_shell_history,
            "get_timeline_diff": self.get_timeline_diff,
            "inspect_git_commit": self.inspect_git_commit,
            "find_last_successful_command": self.find_last_successful_command,
        }
        return handlers[name](**validated)


def bounded_result(result: dict[str, Any], limit: int = 12000) -> dict[str, Any]:
    serialized = json.dumps(result, ensure_ascii=True)
    if len(serialized) <= limit:
        return {"ok": True, "data": result, "truncated": False}
    return {
        "ok": True,
        "preview": serialized[:limit],
        "truncated": True,
        "note": "Result exceeded the size limit; narrow the time range or query.",
    }

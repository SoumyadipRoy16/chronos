"""Plain, sanitized incident summaries; never post to external services."""

from __future__ import annotations

import html
import json
import os
import re
import sqlite3
import unicodedata
from contextlib import closing
from pathlib import Path
from typing import Any, Literal

from chronos.core.differ import compare_timeline
from chronos.security.redactor import REDACTED, redact_text
from chronos.storage.db import get_db_path


def _safe(value: Any, root: str, path: tuple[str, ...] = ()) -> Any:
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            safe_key = _safe(str(key), root)
            child_path = (*path, str(key))
            if path == ("environment",) and key in {
                "env_keys_added",
                "env_keys_removed",
            }:
                # These schema fields contain names only, never environment values.
                result[key] = _safe(item, root, child_path)
            elif safe_key == REDACTED:
                result[REDACTED] = REDACTED
            else:
                result[safe_key] = _safe(item, root, child_path)
        return result
    if isinstance(value, list):
        return [_safe(item, root, path) for item in value]
    if not isinstance(value, str):
        return value
    value = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", value)
    value = "".join(
        char
        for char in value
        if char in "\n\t" or not unicodedata.category(char).startswith("C")
    )
    # Remove the known repo/home prefix even when embedded in commands or messages.
    for prefix, label in ((root, "[repository]"), (str(Path.home()), "[home]")):
        if len(prefix) > 1:
            value = value.replace(prefix, label)
    return redact_text(value)


def incident_data(
    start: str | int,
    end: str | int,
    *,
    repo: Path | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    comparison = compare_timeline(start, end, repo=repo, db_path=db_path)
    database = (db_path or get_db_path()).expanduser().resolve()
    recorded = []
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        for point in (comparison.start, comparison.end):
            row = db.execute(
                "SELECT env_fingerprint_json FROM snapshots WHERE id=?", (point.id,)
            ).fetchone()
            fingerprint = json.loads(row[0]) if row else {}
            recorded.append(
                {
                    "snapshot": point.id,
                    "recorded_at": point.timestamp.isoformat(),
                    "commit": point.git_commit,
                    "branch": point.git_branch,
                    "os": fingerprint.get("os", {}),
                    "runtimes": fingerprint.get("versions", {}),
                }
            )
    data = {
        "format_version": 1,
        "title": "Chronos incident summary",
        "window": {
            "from": comparison.window_start.isoformat(),
            "to": comparison.window_end.isoformat(),
        },
        "snapshots": recorded,
        "code": comparison.code.model_dump(mode="json"),
        "environment": comparison.environment.model_dump(mode="json"),
        "failed_commands": [
            {
                "timestamp": event.timestamp.isoformat(),
                "command": event.command,
                "exit_code": event.exit_code,
                "duration_ms": event.duration_ms,
                "scope": "repository" if event.cwd else "unknown",
            }
            for event in comparison.shell_commands
            if event.failed
        ],
        "notes": [
            *comparison.notes,
            "Only failed commands are exported; unknown cwd is labeled unknown.",
            "File contents and environment values are not included. "
            "Pattern-based redaction is not a guarantee; review before sharing.",
        ],
    }
    return _safe(data, comparison.start.repo_path)


def _cell(value: Any) -> str:
    if value is None:
        return "—"
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True)
    value = html.escape(value, quote=False)
    value = re.sub(r"([\\`*_{}\[\]()#+!|~])", r"\\\1", value)
    return value.replace("@", "&#64;").replace("\n", "<br>").replace("\r", "")


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    return "\n".join(
        [
            "| " + " | ".join(headers) + " |",
            "| " + " | ".join("---" for _ in headers) + " |",
            *("| " + " | ".join(_cell(value) for value in row) + " |" for row in rows),
        ]
    )


def render_markdown(data: dict[str, Any]) -> str:
    parts = [
        "# Chronos incident summary",
        "## Recorded window",
        f"{_cell(data['window']['from'])} → {_cell(data['window']['to'])}",
        _table(
            ["Snapshot", "Recorded at", "Commit", "Branch"],
            [
                [
                    point["snapshot"],
                    point["recorded_at"],
                    point["commit"],
                    point["branch"],
                ]
                for point in data["snapshots"]
            ],
        ),
        "## Environment summary",
        _table(
            ["Snapshot", "OS", "Runtime versions"],
            [
                [point["snapshot"], point["os"], point["runtimes"]]
                for point in data["snapshots"]
            ],
        ),
        "## Code changes",
        _cell(
            data["code"]["stat"] or data["code"]["note"] or "No committed code changes."
        ),
    ]
    if data["code"]["commits"]:
        parts.append(
            _table(
                ["Commit", "Message"],
                [
                    [commit["sha"], commit["message"]]
                    for commit in data["code"]["commits"]
                ],
            )
        )
    env = data["environment"]
    for heading, key in (
        ("Package drift", "packages"),
        ("Lockfile / manifest drift (SHA-256)", "lockfiles"),
        ("Container image drift", "containers"),
    ):
        parts.append(f"## {heading}")
        parts.append(
            _table(
                ["Item", "Change", "From", "To"],
                [
                    [
                        f"{change['manager']}/{change['name']}"
                        if key == "packages"
                        else change["name"],
                        change["kind"],
                        change["before"] if change["before"] is not None else "Absent",
                        change["after"] if change["after"] is not None else "Absent",
                    ]
                    for change in env[key]
                ],
            )
            if env[key]
            else "No detected changes in comparable data."
        )
    parts.extend(
        [
            "## Environment key changes (names only)",
            "Added: " + _cell(env["env_keys_added"]),
            "Removed: " + _cell(env["env_keys_removed"]),
            "## Failed commands",
            _table(
                ["Time", "Command", "Exit", "Duration (ms)", "Scope"],
                [
                    [
                        item["timestamp"],
                        item["command"],
                        item["exit_code"],
                        item["duration_ms"],
                        item["scope"],
                    ]
                    for item in data["failed_commands"]
                ],
            )
            if data["failed_commands"]
            else "No recorded failed commands in this window.",
            "## Evidence limits",
            "\n".join("- " + _cell(note) for note in [*data["notes"], *env["notes"]]),
        ]
    )
    if env["unavailable_managers"]:
        parts.append(
            "Unavailable package managers: " + _cell(env["unavailable_managers"])
        )
    return "\n\n".join(parts) + "\n"


def export_incident(
    start: str | int,
    end: str | int,
    *,
    repo: Path | None = None,
    db_path: Path | None = None,
    format: Literal["markdown", "json"] = "markdown",
) -> str:
    if format not in {"markdown", "json"}:
        raise ValueError("Choose markdown or json")
    data = incident_data(start, end, repo=repo, db_path=db_path)
    return (
        render_markdown(data)
        if format == "markdown"
        else json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    )


def write_export(path: Path, content: str) -> None:
    """Create a private output file; never overwrite an existing file or symlink."""
    fd = os.open(path.expanduser(), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(content)

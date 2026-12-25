"""Background hook receiver: transient stdin payload, redacted transactional writes."""

from __future__ import annotations

import hashlib
import math
import re
import shlex
import sqlite3
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from chronos.security.redactor import redact_text
from chronos.storage.db import connect, event_is_expired, initialize_database

MAX_PAYLOAD = 1024 * 1024


@dataclass(frozen=True)
class HookEvent:
    identity: str
    started: float
    ended: float
    cwd: str
    exit_code: int
    command: str

    @classmethod
    def from_payload(cls, payload: bytes) -> HookEvent:
        if len(payload) > MAX_PAYLOAD:
            raise ValueError("Hook payload exceeds the size limit")
        parts = payload.decode("utf-8", errors="replace").split("\0")
        if len(parts) != 7 or parts[-1] != "":
            raise ValueError("Invalid hook payload")
        identity, started, ended, cwd, status, command, _ = parts
        start, end, code = float(started), float(ended), int(status)
        if not identity or not command or not Path(cwd).is_absolute():
            raise ValueError("Missing hook identity, command or absolute cwd")
        if not math.isfinite(start) or not math.isfinite(end) or not 0 <= code <= 255:
            raise ValueError("Invalid hook timing or exit code")
        datetime.fromtimestamp(start, UTC)
        datetime.fromtimestamp(end, UTC)
        return cls(identity, start, end, cwd, code, command)


def snapshot_target(command: str, cwd: Path) -> Path | None:
    """Recognize direct commands only; never evaluate shell syntax or expansions."""
    try:
        args = shlex.split(command)
    except ValueError:
        return None
    while args and re.fullmatch(r"[A-Za-z_]\w*=.*", args[0], re.DOTALL):
        args.pop(0)
    if args and args[0] == "command":
        args.pop(0)
    if not args:
        return None
    executable = Path(args.pop(0)).name
    if executable == "git":
        root = cwd
        while len(args) >= 2 and args[0] == "-C":
            root = (root / args[1]).resolve()
            args = args[2:]
        return root if args and args[0] == "commit" else None
    if executable in {"python", "python3"} and args[:2] == ["-m", "pip"]:
        executable, args = "pip", args[2:]
    if executable in {"pip", "pip3"} and args and args[0] == "install":
        return cwd
    if executable == "uv" and (
        (args and args[0] in {"add", "sync"}) or args[:2] == ["pip", "install"]
    ):
        return cwd
    if executable == "npm" and args and args[0] in {"install", "i", "ci"}:
        return cwd
    return None


def record_event(event: HookEvent, *, db_path: Path | None = None) -> int | None:
    database = initialize_database(db_path)
    identity = hashlib.sha256(event.identity.encode()).hexdigest()
    with connect(database) as db:
        db.execute("BEGIN IMMEDIATE")
        if event_is_expired(db, datetime.fromtimestamp(event.started, UTC).isoformat()):
            return None
        if db.execute(
            "SELECT 1 FROM hook_events WHERE identity=?", (identity,)
        ).fetchone():
            return None
        command = redact_text(event.command)
        cursor = db.execute(
            "INSERT INTO shell_events(timestamp,cwd,command,exit_code,duration_ms) "
            "VALUES (?,?,?,?,?)",
            (
                datetime.fromtimestamp(event.started, UTC).isoformat(),
                redact_text(event.cwd),
                command,
                event.exit_code,
                max(0, (event.ended - event.started) * 1000),
            ),
        )
        identifier = cursor.lastrowid
        assert identifier is not None
        db.execute(
            "INSERT INTO hook_events(identity,event_id) VALUES (?,?)",
            (identity, identifier),
        )
        db.execute(
            "INSERT INTO timeline_fts(source_type,source_id,shell_command) "
            "VALUES ('shell',?,?)",
            (identifier, command),
        )
    return identifier


def snapshot_after_event(path: Path, db_path: Path | None) -> None:
    from chronos.core.snapshot import take_snapshot

    take_snapshot(path, db_path=db_path)


def process_event(event: HookEvent, *, db_path: Path | None = None) -> int | None:
    identifier = record_event(event, db_path=db_path)
    if identifier is not None and event.exit_code == 0:
        target = snapshot_target(event.command, Path(event.cwd))
        if target is not None:
            try:
                snapshot_after_event(target, db_path)
            except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError):
                # Missing repositories/tools must not discard the committed shell event.
                pass
    return identifier


def main() -> int:
    try:
        payload = sys.stdin.buffer.read(MAX_PAYLOAD + 1)
        process_event(HookEvent.from_payload(payload))
    except Exception:
        # Hook workers never echo command payloads or exception details to the shell.
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

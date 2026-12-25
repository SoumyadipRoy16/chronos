"""History parsing and transactional, idempotent ingestion.

Unchanged files are skipped. Changed files are reconciled using record hashes
and occurrence numbers, preserving repeated commands while tolerating rotation
and truncation. Only complete newline-terminated records are consumed.
"""

from __future__ import annotations

import hashlib
import os
import re
import shlex
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from chronos.security.redactor import redact_text
from chronos.storage.db import connect, event_is_expired, initialize_database

Shell = Literal["bash", "zsh", "fish", "powershell"]


@dataclass(frozen=True)
class ShellEvent:
    command: str
    timestamp: str | None = None
    duration_ms: float | None = None


def _timestamp(value: str) -> str:
    return datetime.fromtimestamp(int(value), UTC).isoformat()


def _plain_commands(lines: list[str]) -> list[ShellEvent]:
    """Keep quoted continuations and heredocs together before redaction."""
    events: list[ShellEvent] = []
    pending: list[str] = []
    delimiters: list[str] = []
    for line in lines:
        pending.append(line)
        if delimiters:
            if line.lstrip("\t") == delimiters[0]:
                delimiters.pop(0)
            if delimiters:
                continue
        else:
            delimiters = re.findall(r"<<-?\s*['\"]?([a-zA-Z_]\w*)", line)
            if delimiters:
                continue
        command = "\n".join(pending)
        try:
            shlex.split(command)
        except ValueError:
            continue
        if line.endswith("\\"):
            continue
        if command.strip():
            events.append(ShellEvent(command))
        pending = []
    return events


def parse_history(text: str, shell: Shell) -> list[ShellEvent]:
    """Parse Bash timestamp blocks, Zsh extended history, or Fish history."""
    if shell not in {"bash", "zsh", "fish", "powershell"}:
        raise ValueError(f"Unsupported shell: {shell}")
    if not text.endswith("\n"):
        text = text[: text.rfind("\n") + 1]
    if shell == "powershell":
        # PSReadLine encodes each embedded newline as backtick + newline.
        # Join the WHOLE record before redaction, including here-strings.
        pending: list[str] = []
        events: list[ShellEvent] = []
        for line in text.removeprefix("\ufeff").split("\n")[:-1]:
            line = line.removesuffix("\r")
            if line.endswith("`"):
                pending.append(line[:-1])
                continue
            pending.append(line)
            command = "\n".join(pending)
            if command.strip():
                events.append(ShellEvent(command))
            pending = []
        return events
    lines = text.splitlines()
    result: list[ShellEvent] = []
    if shell == "fish":
        command: str | None = None
        for line in lines:
            if line.startswith("- cmd: "):
                command = re.sub(
                    r"\\([\\n])",
                    lambda match: "\n" if match[1] == "n" else "\\",
                    line[7:],
                )
            elif command is not None and re.fullmatch(r"\s+when: \d+", line):
                result.append(ShellEvent(command, _timestamp(line.split(":", 1)[1])))
                command = None
        return result
    if shell == "zsh":
        pending = ""
        for line in lines:
            pending += line
            if len(line) - len(line.rstrip("\\")) & 1:
                pending = pending[:-1] + "\n"
                continue
            match = re.match(r"^: (\d+):(\d+);(.*)$", pending, re.DOTALL)
            if match:
                result.append(
                    ShellEvent(match[3], _timestamp(match[1]), int(match[2]) * 1000)
                )
            elif pending:
                result.append(ShellEvent(pending))
            pending = ""
        return result
    if not any(re.fullmatch(r"#\d{9,}", line) for line in lines):
        return _plain_commands(lines)
    timestamp: str | None = None
    command_lines: list[str] = []
    for line in lines:
        if re.fullmatch(r"#\d{9,}", line):
            if command_lines:
                result.append(ShellEvent("\n".join(command_lines), timestamp))
                command_lines = []
            timestamp = _timestamp(line[1:])
        elif timestamp is not None:
            command_lines.append(line)
        elif line:
            result.append(ShellEvent(line))
    if command_lines:
        result.append(ShellEvent("\n".join(command_lines), timestamp))
    return result


def default_history_path(shell: Shell) -> Path:
    if shell == "powershell":
        if sys.platform == "win32":
            base = Path(os.environ.get("APPDATA", str(Path.home() / "AppData/Roaming")))
            return (
                base / "Microsoft/Windows/PowerShell/PSReadLine/ConsoleHost_history.txt"
            )
        base = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local/share")))
        return base / "powershell/PSReadLine/ConsoleHost_history.txt"
    return (
        Path.home()
        / {
            "bash": ".bash_history",
            "zsh": ".zsh_history",
            "fish": ".local/share/fish/fish_history",
        }[shell]
    )


def ingest_history(path: Path, shell: Shell, *, db_path: Path | None = None) -> int:
    """Insert unseen occurrences and update the checkpoint in one transaction.

    Standard history lacks cwd and exit status: these remain unknown. Missing
    timestamps use file mtime, rather than falsely claiming ingestion time.
    """
    raw = path.expanduser().read_bytes()
    complete = raw[: raw.rfind(b"\n") + 1]
    source = hashlib.sha256(
        f"{shell}:{path.expanduser().resolve()}".encode()
    ).hexdigest()
    digest = hashlib.sha256(complete).hexdigest()
    database = initialize_database(db_path)
    with connect(database) as db:
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute(
            "SELECT digest FROM history_sources WHERE source = ?", (source,)
        ).fetchone()
        if previous and previous[0] == digest:
            return 0
        events = parse_history(complete.decode("utf-8", errors="replace"), shell)
        fallback = datetime.fromtimestamp(
            path.expanduser().stat().st_mtime, UTC
        ).isoformat()
        occurrences: Counter[str] = Counter()
        inserted = 0
        for event in events:
            if event_is_expired(db, event.timestamp or fallback):
                continue
            command = redact_text(event.command)
            identity = hashlib.sha256(
                f"{event.timestamp}\0{event.duration_ms}\0{command}".encode()
            ).hexdigest()
            occurrences[identity] += 1
            event_key = f"{identity}:{occurrences[identity]}"
            if db.execute(
                "SELECT 1 FROM history_ingestions WHERE source = ? AND event_key = ?",
                (source, event_key),
            ).fetchone():
                continue
            cursor = db.execute(
                """INSERT INTO shell_events(timestamp, cwd, command, duration_ms)
                   VALUES (?, '', ?, ?)""",
                (event.timestamp or fallback, command, event.duration_ms),
            )
            event_id = cursor.lastrowid
            db.execute(
                "INSERT INTO history_ingestions VALUES (?, ?, ?)",
                (source, event_key, event_id),
            )
            db.execute(
                """INSERT INTO timeline_fts(source_type, source_id, shell_command)
                   VALUES ('shell', ?, ?)""",
                (event_id, command),
            )
            inserted += 1
        db.execute(
            """INSERT INTO history_sources(source, byte_offset, digest) VALUES (?, ?, ?)
               ON CONFLICT(source) DO UPDATE SET
               byte_offset=excluded.byte_offset, digest=excluded.digest""",
            (source, len(complete), digest),
        )
    return inserted

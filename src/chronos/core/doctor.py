"""Read-only health checks: no migrations, startup scripts, or model requests."""

from __future__ import annotations

import http.client
import ipaddress
import json
import os
import sqlite3
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from rich.console import Console
from rich.table import Table
from rich.text import Text

from chronos.agent.config import load_settings
from chronos.core.git_hooks import (
    HOOK_NAMES,
    block_span,
    hook_directory,
    read_hook,
    validate_directory,
)
from chronos.security.redactor import redact_text
from chronos.storage.db import SCHEMA_VERSION, get_db_path


@dataclass(frozen=True)
class Check:
    name: str
    status: Literal["OK", "WARN", "FAIL", "SKIP"]
    detail: str
    hint: str = ""


def check_fts5() -> Check:
    try:
        connection = sqlite3.connect(":memory:")
        try:
            connection.execute("CREATE VIRTUAL TABLE probe USING fts5(content)")
            connection.execute("INSERT INTO probe VALUES ('chronos')")
            assert (
                connection.execute(
                    "SELECT count(*) FROM probe WHERE probe MATCH 'chronos'"
                ).fetchone()[0]
                == 1
            )
        finally:
            connection.close()
    except (sqlite3.Error, AssertionError):
        return Check(
            "SQLite FTS5",
            "FAIL",
            "FTS5 is unavailable",
            "Use a Python build with SQLite FTS5 enabled.",
        )
    return Check("SQLite FTS5", "OK", f"SQLite {sqlite3.sqlite_version}; FTS5 works")


def check_database(path: Path, *, timeout: float) -> list[Check]:
    if not path.exists():
        return [Check("Database", "WARN", "Database is missing", "Run chronos init.")]
    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(
            path.resolve().as_uri() + "?mode=ro", uri=True, timeout=timeout
        )
        connection.execute("PRAGMA query_only=ON")
        deadline = time.monotonic() + timeout
        connection.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        status: Literal["OK", "WARN", "FAIL", "SKIP"] = "OK"
        hint = ""
        if version < SCHEMA_VERSION:
            status, hint = "WARN", "Run chronos init to migrate the database."
        elif version > SCHEMA_VERSION:
            status, hint = "FAIL", "Upgrade Chronos; do not downgrade this database."
        checks = [
            Check(
                "DB schema",
                status,
                f"Version {version}; supported {SCHEMA_VERSION}",
                hint,
            )
        ]
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        required = {
            "snapshots",
            "shell_events",
            "package_states",
            "timeline_fts",
            "git_commits",
            "history_sources",
            "history_ingestions",
            "hook_events",
            "snapshot_pins",
            "retention_state",
        }
        if version == SCHEMA_VERSION and not required <= tables:
            checks.append(
                Check("DB tables", "FAIL", "Schema is incomplete", "Run chronos init.")
            )
        integrity = connection.execute("PRAGMA integrity_check").fetchall()
        healthy = integrity == [("ok",)]
        checks.append(
            Check(
                "DB integrity",
                "OK" if healthy else "FAIL",
                "Integrity check passed" if healthy else "Integrity check failed",
                ""
                if healthy
                else "Back up the database and restore a known-good copy.",
            )
        )
        return checks
    except (OSError, sqlite3.Error):
        return [
            Check(
                "Database",
                "FAIL",
                "Database is unreadable, corrupt, busy, or check timed out",
                "Check permissions, back up the database, and retry with --timeout 10.",
            )
        ]
    finally:
        if connection is not None:
            connection.close()


def check_shell_hooks() -> list[Check]:
    """An exported signal is evidence, not proof of parent-shell function state."""
    active = os.environ.get("CHRONOS_SHELL_HOOK")
    checks = []
    for shell in ("bash", "zsh", "fish", "powershell"):
        reported = active == shell
        checks.append(
            Check(
                f"{shell.title()} hook",
                "OK" if reported else "WARN",
                "Parent environment reports activation (not independently verified)"
                if reported
                else "No activation signal in this process environment",
                ""
                if reported
                else "chronos hook powershell | Out-String | Invoke-Expression"
                if shell == "powershell"
                else "chronos hook fish | source in Fish."
                if shell == "fish"
                else f'eval "$(chronos hook {shell})" in that shell.',
            )
        )
    return checks


def check_git_hooks(repo: Path) -> list[Check]:
    try:
        directory = hook_directory(repo)
        validate_directory(directory)
    except (OSError, ValueError, subprocess.SubprocessError):
        return [
            Check(
                "Git hooks",
                "WARN",
                "No inspectable Git hooks directory",
                "Install Git and select a working tree with --repo.",
            )
        ]
    checks = []
    for name in HOOK_NAMES:
        hint = "Run chronos git-hook install --repo <repository>."
        try:
            hook = read_hook(directory / name)
            installed = block_span(hook.content or b"") is not None
            executable = bool(hook.mode & 0o111)
            if not installed:
                detail = "Chronos block missing (user hook preserved)"
            elif not executable:
                detail = "Chronos block present but hook is not executable"
                hint = "Restore execute permission on this hook."
            else:
                detail = (
                    "Executable Chronos block present; earlier exit/exec may bypass it"
                )
                hint = ""
            checks.append(
                Check(name, "OK" if installed and executable else "WARN", detail, hint)
            )
        except (OSError, ValueError):
            checks.append(
                Check(
                    name,
                    "WARN",
                    "Hook is linked, unreadable, or has malformed markers",
                    "Inspect the hook manually; existing content is unchanged.",
                )
            )
    return checks


def _loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_ollama(*, timeout: float) -> Check:
    try:
        settings = load_settings()
        if not settings.model.startswith(("ollama/", "ollama_chat/")):
            return Check("Ollama", "SKIP", "A non-Ollama model is configured")
        url = urlsplit(settings.api_base)
        port = url.port
        if (
            url.scheme not in {"http", "https"}
            or not _loopback(url.hostname or "")
            or url.username is not None
            or url.password is not None
            or url.query
            or url.fragment
            or url.path not in {"", "/"}
        ):
            return Check(
                "Ollama",
                "WARN",
                "Skipped: endpoint is not a plain local server URL",
                "Set OLLAMA_API_BASE=http://localhost:11434 for a local health check.",
            )
    except (OSError, ValueError):
        return Check(
            "Ollama",
            "FAIL",
            "Invalid or unreadable model configuration",
            "Check ~/.chronos/config.toml and OLLAMA_API_BASE.",
        )
    factory = (
        http.client.HTTPSConnection
        if url.scheme == "https"
        else http.client.HTTPConnection
    )
    connection = factory(url.hostname, port=port, timeout=timeout)
    try:
        # http.client ignores proxy environment variables and does not redirect.
        # Only a model listing is requested; no local evidence or credentials leave.
        connection.request("GET", "/api/tags")
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError("Unexpected HTTP response")
        payload = response.read(1024 * 1024 + 1)
        if len(payload) > 1024 * 1024:
            raise ValueError("Oversized model list")
        data = json.loads(payload)
        if not isinstance(data, dict) or not isinstance(data.get("models"), list):
            raise ValueError("Invalid model list")
        models = data["models"]
        wanted = settings.model.split("/", 1)[1]
        wanted = wanted if ":" in wanted else wanted + ":latest"
        names = {
            item.get("name")
            for item in models
            if isinstance(item, dict) and isinstance(item.get("name"), str)
        }
        normalized = {name if ":" in name else name + ":latest" for name in names}
        if wanted not in normalized:
            return Check(
                "Ollama",
                "WARN",
                "Server reachable; configured model is not listed",
                "Pull the configured model with ollama pull <model>.",
            )
        return Check("Ollama", "OK", "Server reachable; configured model is installed")
    except (OSError, ValueError, http.client.HTTPException):
        return Check(
            "Ollama",
            "WARN",
            "Server unreachable or returned an invalid response",
            "Start Ollama, check its local URL, and pull the configured model.",
        )
    finally:
        connection.close()


def check_service(repo: Path, *, timeout: float = 2) -> Check:
    from chronos.core.service import plan_service, service_status

    try:
        result = service_status(plan_service(repo), timeout=timeout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return Check(
            "Watcher service",
            "WARN",
            "Service configuration cannot be inspected",
            "Check paths and managed service files.",
        )
    status = (
        "OK"
        if result.state == "active"
        else "SKIP"
        if result.state == "not-installed"
        else "WARN"
    )
    return Check(
        "Watcher service",
        status,
        result.detail,
        ""
        if status in {"OK", "SKIP"}
        else "Run chronos service status --repo <repository>.",
    )


def diagnose(repo: Path, *, timeout: float = 2) -> list[Check]:
    if not 0 < timeout <= 10:
        raise ValueError("Diagnostic timeout must be between 0 and 10 seconds")
    supported = sys.version_info >= (3, 11)
    return [
        Check(
            "Python",
            "OK" if supported else "FAIL",
            f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
            "" if supported else "Install Python 3.11 or newer.",
        ),
        check_fts5(),
        *check_database(get_db_path(), timeout=timeout),
        *check_shell_hooks(),
        *check_git_hooks(repo),
        check_service(repo, timeout=timeout),
        check_ollama(timeout=timeout),
    ]


def render_checks(checks: list[Check], console: Console) -> None:
    table = Table(title="Chronos doctor", expand=True)
    for title in ("Check", "Status", "Details / next step"):
        table.add_column(title)
    colors = {"OK": "green", "WARN": "yellow", "FAIL": "red", "SKIP": "dim"}
    for check in checks:
        detail = check.detail + (f"\n{check.hint}" if check.hint else "")
        table.add_row(
            Text(redact_text(check.name)),
            Text(check.status, style=colors[check.status]),
            Text(redact_text(detail)),
        )
    console.print(table)

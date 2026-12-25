"""Opt-in user watcher services; never elevate or overwrite unmanaged files."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import plistlib
import re
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from chronos.core.file_lock import file_lock
from chronos.security.redactor import redact_text
from chronos.storage.db import get_db_path


@dataclass(frozen=True)
class ServicePlan:
    platform: str
    repo: Path
    name: str
    path: Path
    content: bytes

    @property
    def metadata(self) -> Path:
        if self.platform == "Windows":
            # Startup opens files at sign-in; keep metadata and locks elsewhere.
            return Path.home() / ".chronos/services" / (self.name + ".chronos.json")
        return self.path.with_name(self.path.name + ".chronos.json")


@dataclass(frozen=True)
class ServiceStatus:
    state: str
    detail: str


def safe_path(path: Path) -> Path:
    """Check lexical components before resolving; reject links and junctions."""
    path = path.expanduser()
    if ".." in path.parts or any(ord(c) < 32 for c in str(path)):
        raise ValueError(
            "Service paths must not contain traversal or control characters"
        )
    path = path.absolute()
    for part in (path, *path.parents):
        if part.is_symlink() or (hasattr(part, "is_junction") and part.is_junction()):
            raise ValueError("Service paths must not contain links or junctions")
    if redact_text(str(path)) != str(path):
        raise ValueError("Service path contains credential markers")
    return path


def _quote(value: str) -> str:
    return (
        '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'
    )


def plan_service(repo: Path, interval: int = 30) -> ServicePlan:
    if type(interval) is not int or not 5 <= interval <= 86400:
        raise ValueError("Service interval must be between 5 and 86400 seconds")
    root = safe_path(repo)
    home = safe_path(Path.home())
    system = platform.system()
    slug = re.sub(r"[^a-z0-9-]", "-", root.name.lower())[:32] or "repo"
    slug += "-" + hashlib.sha256(os.fsencode(root)).hexdigest()[:16]
    name = "chronos-watch-" + slug
    # Preserve the virtual environment interpreter path rather than resolving it.
    executable = str(Path(sys.executable).absolute())
    if any(ord(c) < 32 for c in executable) or redact_text(executable) != executable:
        raise ValueError("Invalid interpreter path")
    database = safe_path(get_db_path())
    args = [
        executable,
        "-c",
        "from chronos.cli import app; app()",
        "watch",
        "--repo",
        str(root),
        "--interval",
        str(interval),
        "--max-snapshots",
        "100",
    ]
    if system == "Linux":
        config = Path(os.environ.get("XDG_CONFIG_HOME", str(home / ".config")))
        if not config.is_absolute():
            raise ValueError("XDG_CONFIG_HOME must be absolute")
        path = config / "systemd/user" / (name + ".service")
        command = " ".join(_quote(arg).replace("$", "$$") for arg in args)
        content = (
            "# Managed by chronos service\n[Unit]\n"
            "Description=Chronos repository watcher\n"
            "[Service]\nType=exec\nExecStart=" + command + "\n"
            "Environment=" + _quote("CHRONOS_DB_PATH=" + str(database)) + "\n"
            "Restart=no\nUMask=0077\n[Install]\nWantedBy=default.target\n"
        ).encode()
    elif system == "Darwin":
        name = "io.github.soumyadiproy16.chronos.watch." + slug
        path = home / "Library/LaunchAgents" / (name + ".plist")
        content = plistlib.dumps(
            {
                "Label": name,
                "ProgramArguments": args,
                "RunAtLoad": True,
                "EnvironmentVariables": {"CHRONOS_DB_PATH": str(database)},
                "ProcessType": "Background",
                "KeepAlive": False,
            }
        )
    elif system == "Windows":
        appdata = Path(os.environ.get("APPDATA", str(home / "AppData/Roaming")))
        if not appdata.is_absolute():
            raise ValueError("APPDATA must be absolute")
        path = (
            appdata / "Microsoft/Windows/Start Menu/Programs/Startup" / (name + ".cmd")
        )
        for value in [*args, str(database)]:
            if any(c in value for c in '"%!&|<>^\r\n'):
                raise ValueError(
                    "Unsupported command characters in Windows service paths"
                )
        # Every argument is quoted; no inherited delayed expansion or shell profile.
        command = " ".join('"' + arg + '"' for arg in args)
        content = (
            "@echo off\r\nchcp 65001 >nul\r\nrem Managed by chronos service\r\n"
            "setlocal DisableDelayedExpansion\r\n"
            'set "CHRONOS_DB_PATH=' + str(database) + '"\r\n'
            'start "Chronos watcher" /min ' + command + "\r\n"
        ).encode("utf-8")
    else:
        raise ValueError("Unsupported service platform")
    return ServicePlan(system, root, name, safe_path(path), content)


def _read(path: Path) -> bytes | None:
    safe_path(path)
    if not path.exists():
        return None
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 65536:
        raise ValueError("Refusing linked, oversized or non-regular service file")
    return path.read_bytes()


def _owned(plan: ServicePlan) -> bytes | None:
    content, metadata = _read(plan.path), _read(plan.metadata)
    if content is None and metadata is None:
        return None
    try:
        record = json.loads(metadata or b"{}")
        valid = (
            content is not None
            and record["repo"] == str(plan.repo)
            and record["name"] == plan.name
            and record["sha256"] == hashlib.sha256(content).hexdigest()
        )
    except (ValueError, KeyError, TypeError):
        valid = False
    if not valid:
        raise ValueError(
            "Service files are unmanaged or modified; refusing to overwrite"
        )
    return content


def _run(args: list[str], timeout: float = 10) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        shell=False,
        stdin=subprocess.DEVNULL,
    )


def _checked(args: list[str]) -> None:
    try:
        result = _run(args)
        if result.returncode:
            raise ValueError(
                "User service manager failed; definition retained for retry"
            )
    except (OSError, subprocess.SubprocessError):
        raise ValueError("User service manager unavailable or timed out") from None


def _domain() -> str:
    return f"gui/{os.getuid()}"


def service_status(plan: ServicePlan, *, timeout: float = 2) -> ServiceStatus:
    if _owned(plan) is None:
        return ServiceStatus("not-installed", "No watcher service installed")
    if plan.platform == "Windows":
        return ServiceStatus(
            "configured",
            "Startup helper configured for next sign-in; running state is not verified",
        )
    try:
        if plan.platform == "Linux":
            result = _run(
                [
                    "systemctl",
                    "--user",
                    "show",
                    plan.name + ".service",
                    "--property=ActiveState",
                    "--value",
                ],
                timeout,
            )
            state = result.stdout.strip()
            if result.returncode == 0 and state in {
                "active",
                "inactive",
                "failed",
                "activating",
                "deactivating",
            }:
                return ServiceStatus(state, "systemd user watcher: " + state)
        else:
            result = _run(["launchctl", "print", _domain() + "/" + plan.name], timeout)
            if result.returncode == 113:
                return ServiceStatus("not-loaded", "LaunchAgent is not loaded")
            if result.returncode == 0:
                active = bool(
                    re.search(r"^\s*state = running\s*$", result.stdout, re.M)
                )
                return ServiceStatus(
                    "active" if active else "inactive",
                    "LaunchAgent running" if active else "LaunchAgent loaded but idle",
                )
    except (OSError, subprocess.SubprocessError):
        pass
    return ServiceStatus(
        "unknown", "User service manager unavailable or status unknown"
    )


def _write(path: Path, content: bytes) -> None:
    safe_path(path)
    fd, name = tempfile.mkstemp(prefix=".chronos-service-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def manage_service(plan: ServicePlan, action: str, *, dry_run: bool = False) -> str:
    if action not in {"install", "uninstall", "status"}:
        raise ValueError("Unknown service action")
    original = _owned(plan)
    if dry_run:
        content = plan.content if action == "install" else original
        return f"Would {action}: {plan.path}\n" + (
            (content or b"No installed definition").decode("utf-8")
        )
    if action == "status":
        return service_status(plan).detail
    if action == "install" and not plan.repo.is_dir():
        raise ValueError("Repository directory does not exist")
    if action == "uninstall" and original is None:
        return "Watcher service is already absent"
    safe_path(plan.path.parent).mkdir(parents=True, exist_ok=True, mode=0o700)
    safe_path(plan.metadata.parent).mkdir(parents=True, exist_ok=True, mode=0o700)
    with file_lock(plan.metadata.parent / ".chronos-service.lock"):
        if _owned(plan) != original:
            raise ValueError("Service files changed; retry")
        if action == "uninstall":
            if plan.platform == "Linux":
                _checked(
                    ["systemctl", "--user", "disable", "--now", plan.name + ".service"]
                )
            elif plan.platform == "Darwin":
                state = service_status(plan).state
                if state != "not-loaded":
                    _checked(["launchctl", "bootout", _domain() + "/" + plan.name])
            plan.path.unlink()
            plan.metadata.unlink()
            if plan.platform == "Linux":
                _checked(["systemctl", "--user", "daemon-reload"])
            return (
                "Startup helper removed; any running watcher must be stopped separately"
                if plan.platform == "Windows"
                else "Watcher service removed"
            )
        state = service_status(plan).state if original else "not-installed"
        changed = original != plan.content
        if original and changed and plan.platform == "Darwin" and state != "not-loaded":
            _checked(["launchctl", "bootout", _domain() + "/" + plan.name])
        if changed:
            try:
                _write(plan.path, plan.content)
                _write(
                    plan.metadata,
                    json.dumps(
                        {
                            "repo": str(plan.repo),
                            "name": plan.name,
                            "sha256": hashlib.sha256(plan.content).hexdigest(),
                        }
                    ).encode(),
                )
            except OSError:
                if original is None:
                    plan.path.unlink(missing_ok=True)
                else:
                    _write(plan.path, original)
                raise
        if plan.platform == "Linux":
            _checked(["systemctl", "--user", "daemon-reload"])
            _checked(["systemctl", "--user", "enable", "--now", plan.name + ".service"])
            if changed and original:
                _checked(["systemctl", "--user", "restart", plan.name + ".service"])
        elif plan.platform == "Darwin":
            if changed or state == "not-loaded":
                _checked(["launchctl", "bootstrap", _domain(), str(plan.path)])
            elif state == "unknown":
                raise ValueError(
                    "Cannot verify LaunchAgent; inspect user service manager"
                )
        return service_status(plan).detail

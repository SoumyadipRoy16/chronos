"""Read-only runtime, package, OS and port snapshots; never captures env values."""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import platform
import shutil
import stat
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psutil

from chronos.security.redactor import REDACTED, redact_text

LOCKFILES = (
    "pyproject.toml",
    "package.json",
    "uv.lock",
    "package-lock.json",
    "poetry.lock",
    "Cargo.lock",
    "Dockerfile",
    "docker-compose.yml",
    "pnpm-lock.yaml",
    "yarn.lock",
    "compose.yaml",
)
MAX_LOCKFILE_BYTES = 32 * 1024 * 1024
DOCKER_TIMEOUT = 3


def collect_lockfiles(
    path: Path, *, names: tuple[str, ...] = LOCKFILES
) -> dict[str, str | None]:
    """Hash allowlisted root files; None means absent, omitted means unobserved."""
    result: dict[str, str | None] = {}
    for name in names:
        if name not in LOCKFILES:
            raise ValueError("Only allowlisted root manifests can be hashed")
        try:
            # Nonblocking open avoids hanging on FIFOs; never follow a symlink.
            fd = os.open(path / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                before = os.fstat(stream.fileno())
                if (
                    not stat.S_ISREG(before.st_mode)
                    or before.st_size > MAX_LOCKFILE_BYTES
                ):
                    continue
                digest = hashlib.sha256()
                size = 0
                while chunk := stream.read(65536):
                    size += len(chunk)
                    if size > MAX_LOCKFILE_BYTES:
                        break
                    digest.update(chunk)
                after = os.fstat(stream.fileno())
                if (
                    size <= MAX_LOCKFILE_BYTES
                    and size == before.st_size
                    and (before.st_size, before.st_mtime_ns, before.st_ctime_ns)
                    == (after.st_size, after.st_mtime_ns, after.st_ctime_ns)
                ):
                    result[name] = digest.hexdigest()
        except FileNotFoundError:
            result[name] = None
        except OSError:
            # Permission errors, symlinks and special files are unknown, not absent.
            pass
    return result


def collect_containers(path: Path) -> dict[str, str] | None:
    """Observe only running container names/images. None is unavailable, {} is empty."""
    if os.environ.get("CHRONOS_COLLECT_DOCKER", "1") == "0":
        return None
    docker = shutil.which("docker")
    if not docker:
        return None
    try:
        result = subprocess.run(
            [docker, "ps", "--format", "{{json .Names}}\t{{json .Image}}"],
            cwd=path,
            capture_output=True,
            text=True,
            timeout=DOCKER_TIMEOUT,
            check=False,
        )
        if result.returncode:
            return None
        containers: dict[str, str] = {}
        for line in result.stdout.splitlines():
            name_json, image_json = line.split("\t")
            name, image = json.loads(name_json), json.loads(image_json)
            if (
                not isinstance(name, str)
                or not name
                or not isinstance(image, str)
                or not image
            ):
                return None
            safe_name = redact_text(name)
            # Redacted identities cannot be matched reliably across observations.
            if safe_name == REDACTED or safe_name in containers:
                return None
            containers[safe_name] = redact_text(image)
        return dict(sorted(containers.items()))
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


@dataclass(frozen=True)
class EnvironmentState:
    fingerprint: dict[str, Any]
    packages: dict[str, dict[str, str]]


def _run_json(command: list[str], cwd: Path) -> Any:
    try:
        result = subprocess.run(
            command, cwd=cwd, capture_output=True, text=True, timeout=20, check=False
        )
        # npm can exit nonzero while still reporting its installed dependency tree.
        return json.loads(result.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None


def collect_environment(path: Path) -> EnvironmentState:
    versions = {"python": platform.python_version()}
    unavailable: list[str] = []
    for executable in ("node", "rustc", "uv", "npm"):
        binary = shutil.which(executable)
        if not binary:
            unavailable.append(executable)
            continue
        try:
            result = subprocess.run(
                [binary, "--version"],
                capture_output=True,
                text=True,
                timeout=10,
                check=True,
            )
            versions[executable] = result.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            unavailable.append(executable)
    packages: dict[str, dict[str, str]] = {
        "pip": {
            dist.metadata["Name"]: dist.version
            for dist in importlib.metadata.distributions()
            if dist.metadata["Name"]
        }
    }
    uv = shutil.which("uv")
    if uv:
        data = _run_json(
            [uv, "pip", "list", "--python", sys.executable, "--format", "json"], path
        )
        if isinstance(data, list):
            packages["uv"] = {
                str(item["name"]): str(item["version"])
                for item in data
                if isinstance(item, dict) and "name" in item and "version" in item
            }
        else:
            unavailable.append("uv packages")
    npm = shutil.which("npm")
    if npm:
        data = _run_json([npm, "list", "--depth=0", "--json", "--ignore-scripts"], path)
        if isinstance(data, dict) and isinstance(data.get("dependencies", {}), dict):
            packages["npm"] = {
                name: str(details["version"])
                for name, details in data.get("dependencies", {}).items()
                if isinstance(details, dict) and "version" in details
            }
        else:
            unavailable.append("npm packages")
    else:
        unavailable.append("npm")
    ports: list[int] = []
    try:
        ports = sorted(
            {
                item.laddr.port
                for item in psutil.net_connections(kind="inet")
                if item.status == psutil.CONN_LISTEN and item.laddr
            }
        )
    except (psutil.Error, OSError):
        unavailable.append("ports")
    lockfiles = collect_lockfiles(path)
    unavailable.extend(
        f"lockfile:{name}" for name in LOCKFILES if name not in lockfiles
    )
    containers = collect_containers(path)
    if containers is None:
        unavailable.append("docker")
    return EnvironmentState(
        {
            "os": {
                "system": platform.system(),
                "release": platform.release(),
                "machine": platform.machine(),
            },
            "versions": versions,
            "env_keys": sorted(os.environ),
            "listening_ports": ports,
            "lockfiles": lockfiles,
            "containers": containers,
            "unavailable": sorted(set(unavailable)),
        },
        packages,
    )


def diff_packages(
    before: dict[str, dict[str, str]], after: dict[str, dict[str, str]]
) -> dict[str, list[dict[str, str]]]:
    """Compare manager-qualified package identities across two snapshots."""
    result: dict[str, list[dict[str, str]]] = {
        "added": [],
        "removed": [],
        "changed": [],
    }
    for manager in sorted(before.keys() | after.keys()):
        old, new = before.get(manager, {}), after.get(manager, {})
        for name in sorted(old.keys() | new.keys()):
            base = {"manager": manager, "name": name}
            if name not in old:
                result["added"].append({**base, "version": new[name]})
            elif name not in new:
                result["removed"].append({**base, "version": old[name]})
            elif old[name] != new[name]:
                result["changed"].append(
                    {**base, "before": old[name], "after": new[name]}
                )
    return result

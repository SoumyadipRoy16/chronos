"""Read-only runtime, package, OS and port snapshots; never captures env values."""

from __future__ import annotations

import importlib.metadata
import json
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psutil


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

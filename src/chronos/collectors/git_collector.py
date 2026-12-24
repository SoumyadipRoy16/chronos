"""Read-only Git metadata collection; never changes the index or working tree."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class GitState:
    repo_path: str
    commit: str | None
    branch: str | None
    dirty_files: list[str]
    commits: list[tuple[str, str]]


def collect_git(path: Path, *, limit: int = 20) -> GitState:
    if limit < 1:
        raise ValueError("Commit limit must be positive")

    def git(*args: str, optional: bool = False) -> str:
        result = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-C", str(path), *args],
            capture_output=True,
            text=True,
            timeout=15,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
            check=False,
        )
        if result.returncode and not optional:
            raise ValueError("Unable to inspect Git repository")
        return result.stdout if result.returncode == 0 else ""

    root = git("rev-parse", "--show-toplevel").strip()
    commit = git("rev-parse", "--verify", "HEAD", optional=True).strip() or None
    branch = git("symbolic-ref", "--short", "-q", "HEAD", optional=True).strip() or None
    status = git("status", "--porcelain=v1", "-z")
    dirty_files = [entry for entry in status.split("\0") if entry]
    commits: list[tuple[str, str]] = []
    if commit:
        log = git("log", f"-{limit}", "--format=%H%x00%B%x00")
        parts = log.split("\0")
        commits = [
            (parts[index].strip(), parts[index + 1].strip())
            for index in range(0, len(parts) - 1, 2)
        ]
    return GitState(root, commit, branch, dirty_files, commits)

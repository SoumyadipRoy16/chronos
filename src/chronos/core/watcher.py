"""Foreground, drift-only snapshots from bounded read-only repository probes."""

from __future__ import annotations

import math
import os
import signal
import subprocess
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from types import FrameType

from chronos.collectors.env_collector import collect_lockfiles
from chronos.core.snapshot import take_snapshot

MANIFESTS = (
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


@dataclass(frozen=True)
class WatchState:
    head: bytes
    branch: bytes
    tracked_dirty: int
    untracked: int
    manifests: tuple[tuple[str, str | None], ...]


def _git(repo: Path, *args: str, optional: bool = False) -> bytes:
    result = subprocess.run(
        ["git", "-c", "core.fsmonitor=false", "-C", str(repo), *args],
        capture_output=True,
        timeout=10,
        env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
    )
    if result.returncode:
        if optional and result.returncode == 1:
            return b""
        raise ValueError("Cannot inspect repository for watching")
    return result.stdout.rstrip(b"\n")


def repository_root(repo: Path) -> Path:
    return Path(os.fsdecode(_git(repo, "rev-parse", "--show-toplevel"))).resolve()


def observe(repo: Path) -> WatchState:
    """Keep paths/content out of storage; count rename records only once."""
    head = _git(repo, "rev-parse", "--verify", "--quiet", "HEAD", optional=True)
    branch = _git(repo, "symbolic-ref", "--quiet", "HEAD", optional=True)
    status = _git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    entries = iter(status.split(b"\0"))
    tracked_dirty = untracked = 0
    for entry in entries:
        if not entry:
            continue
        if len(entry) < 4 or entry[2:3] != b" ":
            raise ValueError("Malformed Git status while watching")
        if entry.startswith(b"?? "):
            untracked += 1
        else:
            tracked_dirty += 1
            if b"R" in entry[:2] or b"C" in entry[:2]:
                if not next(entries, b""):
                    raise ValueError("Incomplete Git rename status while watching")
    tracked = set(
        _git(repo, "ls-files", "--cached", "-z", "--", *MANIFESTS).split(b"\0")
    )
    names = tuple(name for name in MANIFESTS if name.encode() in tracked)
    hashes = collect_lockfiles(repo, names=names)
    if len(hashes) != len(names):
        raise ValueError("Cannot safely read a tracked manifest; watch stopped")
    return WatchState(
        head, branch, tracked_dirty, untracked, tuple(sorted(hashes.items()))
    )


@contextmanager
def shutdown_signals(stop: Event) -> Iterator[None]:
    """Wake an interval wait; allow an in-flight snapshot transaction to finish."""
    previous = {}

    def request_stop(signum: int, frame: FrameType | None) -> None:
        stop.set()

    try:
        for signum in (signal.SIGINT, signal.SIGTERM):
            previous[signum] = signal.signal(signum, request_stop)
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def watch(
    repo: Path,
    *,
    interval: float = 30,
    max_snapshots: int = 100,
    on_ready: Callable[[], None] | None = None,
    on_snapshot: Callable[[int], None] | None = None,
) -> int:
    """An initial baseline creates no DB. Stop on errors instead of guessing drift."""
    if not math.isfinite(interval) or interval < 5:
        raise ValueError("Watch interval must be finite and at least 5 seconds")
    if (
        isinstance(max_snapshots, bool)
        or not isinstance(max_snapshots, int)
        or max_snapshots < 1
    ):
        raise ValueError("Maximum snapshots must be a positive integer")
    stop = Event()
    recorded = 0
    with shutdown_signals(stop):
        root = repository_root(repo)
        previous = observe(root)
        if on_ready:
            on_ready()
        while recorded < max_snapshots and not stop.wait(interval):
            current = observe(root)
            if stop.is_set():
                break
            if current != previous:
                snapshot_id = take_snapshot(root)
                recorded += 1
                if on_snapshot:
                    on_snapshot(snapshot_id)
            previous = current
    return recorded

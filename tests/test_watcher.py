from __future__ import annotations

import hashlib
import os
import signal
import sqlite3
import subprocess
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from chronos.cli import app
from chronos.core import watcher


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        [
            "git",
            "-c",
            "user.name=Watch Test",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "-c",
            f"core.hooksPath={os.devnull}",
            "-C",
            str(repo),
            *args,
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q")
    (tmp_path / "pyproject.toml").write_text('[project]\nversion="0.1.0"\n')
    (tmp_path / "code.py").write_text("print('hello')\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "baseline")
    return tmp_path


class ScriptedStop:
    def __init__(self, steps: list[Callable[[], None]]) -> None:
        self.steps = iter(steps)
        self.stopped = False
        self.intervals: list[float] = []

    def set(self) -> None:
        self.stopped = True

    def is_set(self) -> bool:
        return self.stopped

    def wait(self, timeout: float) -> bool:
        self.intervals.append(timeout)
        step = next(self.steps, None)
        if step is None:
            self.set()
        else:
            step()
        return self.stopped


def test_idle_creates_no_database(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    database = repo.parent / "watch.db"
    monkeypatch.setenv("CHRONOS_DB_PATH", str(database))
    stop = ScriptedStop([lambda: None] * 4)
    monkeypatch.setattr(watcher, "Event", lambda: stop)
    record = Mock(side_effect=AssertionError("Idle watcher must not collect packages"))
    monkeypatch.setattr(watcher, "take_snapshot", record)
    assert watcher.watch(repo) == 0
    assert stop.intervals == [30] * 5
    record.assert_not_called()
    assert not database.exists()


def test_drift_then_idle_and_cap(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manifest = repo / "pyproject.toml"
    steps = [
        lambda: manifest.write_text('version="0.2.0"'),
        lambda: None,
        lambda: manifest.write_text('version="0.3.0"'),
        lambda: pytest.fail("Cap must stop without another poll"),
    ]
    stop = ScriptedStop(steps)
    monkeypatch.setattr(watcher, "Event", lambda: stop)
    record = Mock(side_effect=[10, 11])
    notified = Mock()
    monkeypatch.setattr(watcher, "take_snapshot", record)
    assert watcher.watch(repo, interval=5, max_snapshots=2, on_snapshot=notified) == 2
    assert [call.args for call in record.call_args_list] == [(repo.resolve(),)] * 2
    assert [call.args for call in notified.call_args_list] == [(10,), (11,)]
    assert stop.intervals == [5] * 3


def test_git_state_and_read_only_index(repo: Path) -> None:
    index = repo / ".git/index"
    before = index.read_bytes(), index.stat().st_mtime_ns
    clean = watcher.observe(repo)
    assert clean.tracked_dirty == clean.untracked == 0
    assert watcher.observe(repo) == clean
    assert (index.read_bytes(), index.stat().st_mtime_ns) == before
    (repo / "code.py").write_text("changed\n")
    dirty = watcher.observe(repo)
    assert dirty.tracked_dirty == 1 and dirty != clean
    git(repo, "add", "code.py")
    git(repo, "commit", "-qm", "changed")
    assert watcher.observe(repo).head != clean.head
    git(repo, "checkout", "-qb", "another-branch")
    assert watcher.observe(repo).branch != clean.branch
    git(repo, "checkout", "--detach", "-q")
    assert watcher.observe(repo).branch == b""


def test_rename_and_untracked_counts(repo: Path) -> None:
    git(repo, "mv", "code.py", "renamed.py")
    (repo / "folder").mkdir()
    (repo / "folder/one").write_text("one")
    (repo / "folder/two\nlines").write_text("two")
    state = watcher.observe(repo)
    assert state.tracked_dirty == 1
    assert state.untracked == 2


def test_manifest_digests_and_tracking(repo: Path) -> None:
    before = watcher.observe(repo)
    manifest = repo / "pyproject.toml"
    original = manifest.read_bytes()
    assert dict(before.manifests)[manifest.name] == hashlib.sha256(original).hexdigest()
    # An mtime touch alone is not drift.
    os.utime(manifest, None)
    assert watcher.observe(repo) == before
    manifest.write_text("API_KEY=never-persist-me")
    changed = watcher.observe(repo)
    assert changed != before and "never-persist-me" not in repr(changed)
    manifest.unlink()
    assert dict(watcher.observe(repo).manifests)[manifest.name] is None
    (repo / "package.json").write_text("untracked A")
    untracked = watcher.observe(repo)
    assert "package.json" not in dict(untracked.manifests)
    (repo / "package.json").write_text("untracked B")
    assert watcher.observe(repo) == untracked
    git(repo, "add", "package.json")
    assert "package.json" in dict(watcher.observe(repo).manifests)
    git(repo, "rm", "--cached", "-f", "package.json")
    assert "package.json" not in dict(watcher.observe(repo).manifests)


def test_unborn_repo_and_subdirectory(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q")
    (tmp_path / "nested").mkdir()
    assert watcher.repository_root(tmp_path / "nested") == tmp_path.resolve()
    state = watcher.observe(tmp_path)
    assert state.head == b"" and state.branch


def test_unsafe_manifest_fails_closed(repo: Path) -> None:
    external = repo / "private"
    external.write_text("PASSWORD=not-to-be-read")
    manifest = repo / "pyproject.toml"
    manifest.unlink()
    manifest.symlink_to(external)
    with pytest.raises(ValueError, match="safely read"):
        watcher.observe(repo)


@pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM])
def test_signal_shutdown_and_restoration(
    repo: Path, signum: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
    stop = ScriptedStop([lambda: signal.raise_signal(signum)])
    monkeypatch.setattr(watcher, "Event", lambda: stop)
    record = Mock()
    monkeypatch.setattr(watcher, "take_snapshot", record)
    assert watcher.watch(repo) == 0
    assert stop.is_set()
    record.assert_not_called()
    assert all(signal.getsignal(sig) == old for sig, old in handlers.items())


def test_stop_during_probe_skips_snapshot(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stop = ScriptedStop([lambda: None])
    original = watcher.observe(repo)
    calls = 0

    def observe(path: Path) -> watcher.WatchState:
        nonlocal calls
        calls += 1
        if calls > 1:
            stop.set()
            return replace(original, tracked_dirty=1)
        return original

    monkeypatch.setattr(watcher, "Event", lambda: stop)
    monkeypatch.setattr(watcher, "observe", observe)
    record = Mock()
    monkeypatch.setattr(watcher, "take_snapshot", record)
    assert watcher.watch(repo) == 0
    record.assert_not_called()


def test_failed_snapshot_stops_and_restores_handlers(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    previous = signal.getsignal(signal.SIGTERM)
    stop = ScriptedStop([lambda: (repo / "new").write_text("new")])
    monkeypatch.setattr(watcher, "Event", lambda: stop)
    monkeypatch.setattr(
        watcher, "take_snapshot", Mock(side_effect=sqlite3.OperationalError("locked"))
    )
    with pytest.raises(sqlite3.OperationalError):
        watcher.watch(repo)
    assert signal.getsignal(signal.SIGTERM) == previous


@pytest.mark.parametrize("interval", [0, 4.99, float("inf"), float("nan")])
def test_invalid_interval(tmp_path: Path, interval: float) -> None:
    with pytest.raises(ValueError, match="interval"):
        watcher.watch(tmp_path, interval=interval)


@pytest.mark.parametrize("cap", [0, -1, True, 1.5])
def test_invalid_cap(tmp_path: Path, cap: int) -> None:
    with pytest.raises(ValueError, match="positive integer"):
        watcher.watch(tmp_path, max_snapshots=cap)


def test_cli_bounds_and_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for arguments in (["--interval", "1"], ["--max-snapshots", "0"]):
        assert CliRunner().invoke(app, ["watch", *arguments]).exit_code == 2
    monkeypatch.setattr(
        watcher, "watch", Mock(side_effect=ValueError("TOKEN=never-print-me"))
    )
    result = CliRunner().invoke(app, ["watch", "--repo", str(tmp_path)])
    assert result.exit_code == 1
    assert "never-print-me" not in result.output
    assert "[REDACTED]" in result.output


@pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM])
def test_cli_signal_interrupts_long_wait(
    repo: Path, tmp_path: Path, signum: int
) -> None:
    import sys
    import time

    log = tmp_path.parent / f"watch-{tmp_path.name}-{signum}.log"
    database = tmp_path.parent / f"watch-{tmp_path.name}.db"
    with log.open("w") as output:
        process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "from chronos.cli import app; app()",
                "watch",
                "--repo",
                str(repo),
                "--interval",
                "30",
            ],
            stdout=output,
            stderr=subprocess.STDOUT,
            env={**os.environ, "CHRONOS_DB_PATH": str(database)},
        )
        try:
            deadline = time.monotonic() + 20
            while "Baseline observed" not in log.read_text():
                assert process.poll() is None, log.read_text()
                assert time.monotonic() < deadline, log.read_text()
                time.sleep(0.05)
            process.send_signal(signum)
            assert process.wait(timeout=5) == 0, log.read_text()
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
    assert "0 snapshots recorded" in log.read_text()
    assert not database.exists()

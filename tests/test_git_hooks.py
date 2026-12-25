from __future__ import annotations

import os
import shlex
import stat
import subprocess
import time
from pathlib import Path
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from chronos.cli import app
from chronos.collectors.env_collector import EnvironmentState
from chronos.core import git_hooks, snapshot
from chronos.core.git_hooks import END, HOOK_NAMES, START, hook_directory, manage_hooks
from chronos.storage.db import connect


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        text=True,
        capture_output=True,
        check=True,
        timeout=10,
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    root = tmp_path / "repo with 'quotes' $literal"
    root.mkdir()
    git(root, "-c", "init.templateDir=", "init", "-q")
    git(root, "config", "user.name", "Hook Test")
    git(root, "config", "user.email", "hook@example.invalid")
    git(root, "config", "commit.gpgsign", "false")
    git(root, "commit", "--allow-empty", "-qm", "initial")
    return root


def test_install_idempotent_executable_and_remove(repo: Path) -> None:
    assert manage_hooks(repo, install=True) == list(HOOK_NAMES)
    directory = hook_directory(repo)
    contents = {name: (directory / name).read_bytes() for name in HOOK_NAMES}
    for name in HOOK_NAMES:
        path = directory / name
        assert stat.S_IMODE(path.stat().st_mode) == 0o755
        assert contents[name].count(START) == contents[name].count(END) == 1
        subprocess.run(["sh", "-n", str(path)], check=True)
    assert manage_hooks(repo, install=True) == []
    assert contents == {name: (directory / name).read_bytes() for name in HOOK_NAMES}
    assert manage_hooks(repo, install=False) == list(HOOK_NAMES)
    assert all(not (directory / name).exists() for name in HOOK_NAMES)
    assert manage_hooks(repo, install=False) == []


@pytest.mark.parametrize("ending", [b"", b"\n", b"\n\n"])
@pytest.mark.parametrize("mode", [0o644, 0o700, 0o750])
def test_round_trip_preserves_user_bytes_and_mode(
    repo: Path, ending: bytes, mode: int
) -> None:
    directory = hook_directory(repo)
    directory.mkdir()
    path = directory / "post-merge"
    original = b"#!/bin/sh\n# user-owned comment\nprintf user" + ending
    path.write_bytes(original)
    path.chmod(mode)
    manage_hooks(repo, install=True)
    assert path.read_bytes().startswith(original)
    assert stat.S_IMODE(path.stat().st_mode) == mode | 0o111
    assert manage_hooks(repo, install=True) == []
    manage_hooks(repo, install=False)
    assert path.read_bytes() == original
    assert stat.S_IMODE(path.stat().st_mode) == mode


def test_uninstall_preserves_later_user_additions(repo: Path) -> None:
    manage_hooks(repo, install=True)
    path = hook_directory(repo) / "post-checkout"
    path.write_bytes(path.read_bytes() + b"\nprintf 'added later'\n")
    manage_hooks(repo, install=False)
    assert path.read_bytes() == b"#!/bin/sh\n\nprintf 'added later'\n"


@pytest.mark.parametrize(
    "content",
    [
        b"#!/usr/bin/python3\nprint('user')\n",
        b"#!/bin/sh -e\ntrue\n",
        b"#!/bin/sh\r\ntrue\r\n",
        b"#!/bin/sh\n\0",
        START + b"\n",
        END + b"\n",
        START + b"\n" + END + b"\n" + START + b"\n",
    ],
)
def test_unsupported_or_malformed_hooks_are_never_changed(
    repo: Path, content: bytes
) -> None:
    directory = hook_directory(repo)
    directory.mkdir()
    path = directory / "post-rewrite"
    path.write_bytes(content)
    with pytest.raises(ValueError):
        manage_hooks(repo, install=True)
    assert path.read_bytes() == content
    assert not (directory / "post-checkout").exists()
    assert not (directory / "post-merge").exists()


def test_uninstall_rejects_malformed_markers_before_any_change(repo: Path) -> None:
    manage_hooks(repo, install=True)
    directory = hook_directory(repo)
    first = (directory / "post-checkout").read_bytes()
    (directory / "post-rewrite").write_bytes(START + b"\n")
    with pytest.raises(ValueError):
        manage_hooks(repo, install=False)
    assert (directory / "post-checkout").read_bytes() == first


@pytest.mark.parametrize("link", ["symlink", "hardlink"])
def test_linked_hook_refused(repo: Path, tmp_path: Path, link: str) -> None:
    original = tmp_path / "private-hook"
    original.write_text("#!/bin/sh\necho user\n")
    directory = hook_directory(repo)
    directory.mkdir()
    target = directory / "post-merge"
    if link == "symlink":
        target.symlink_to(original)
    else:
        target.hardlink_to(original)
    for install in (True, False):
        with pytest.raises(ValueError):
            manage_hooks(repo, install=install)
    assert original.read_text() == "#!/bin/sh\necho user\n"


def test_custom_hook_directory_and_worktree(repo: Path, tmp_path: Path) -> None:
    shared = tmp_path / "shared hooks"
    git(repo, "config", "core.hooksPath", str(shared))
    assert hook_directory(repo) == shared
    manage_hooks(repo, install=True)
    # Worktree creation would execute hooks, so remove before constructing the fixture.
    manage_hooks(repo, install=False)
    other = tmp_path / "other tree"
    git(repo, "worktree", "add", "--detach", str(other))
    assert hook_directory(other) == shared
    assert manage_hooks(other, install=True) == list(HOOK_NAMES)
    assert manage_hooks(repo, install=True) == []
    manage_hooks(other, install=False)
    git(repo, "config", "--unset", "core.hooksPath")
    assert hook_directory(other) == hook_directory(repo)


def test_relative_hook_directory_resolved_from_root(repo: Path) -> None:
    git(repo, "config", "core.hooksPath", ".custom/hooks")
    nested = repo / "nested"
    nested.mkdir()
    assert hook_directory(nested) == repo / ".custom/hooks"
    manage_hooks(nested, install=True)
    assert (repo / ".custom/hooks/post-merge").exists()


def test_symlink_directory_refused(repo: Path, tmp_path: Path) -> None:
    destination = tmp_path / "external"
    destination.mkdir()
    hook_directory(repo).symlink_to(destination, target_is_directory=True)
    with pytest.raises(ValueError):
        manage_hooks(repo, install=True)
    assert list(destination.iterdir()) == []


def test_write_failure_rolls_back_completed_edits(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write = git_hooks._write

    def fail_second(file: git_hooks.HookFile) -> None:
        if file.path.name == "post-merge" and file.content is not None:
            raise OSError("simulated write failure")
        write(file)

    monkeypatch.setattr(git_hooks, "_write", fail_second)
    with pytest.raises(OSError):
        manage_hooks(repo, install=True)
    assert not any((hook_directory(repo) / name).exists() for name in HOOK_NAMES)


def test_nonblocking_hooks_preserve_user_stdin_output_and_status(
    repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release, started = tmp_path / "release", tmp_path / "started"
    worker = tmp_path / "fake python 'quoted'"
    worker.write_text(
        "#!/bin/sh\n"
        f"printf 'started\\n' >> {shlex.quote(str(started))}\n"
        f"while [ ! -f {shlex.quote(str(release))} ]; do sleep 0.01; done\n"
    )
    worker.chmod(0o755)
    monkeypatch.setattr(git_hooks.sys, "executable", str(worker))
    directory = hook_directory(repo)
    directory.mkdir()
    original = b"#!/bin/sh\nread -r mapping\nprintf '%s' \"$mapping\"\nfalse\n"
    for name in HOOK_NAMES:
        (directory / name).write_bytes(original)
    manage_hooks(repo, install=True)
    try:
        for name in HOOK_NAMES:
            result = subprocess.run(
                [str(directory / name)],
                cwd=repo,
                input="old-sha new-sha\n",
                text=True,
                capture_output=True,
                timeout=3,
            )
            assert result.returncode == 1
            assert result.stdout == "old-sha new-sha"
            assert result.stderr == ""
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if started.exists() and len(started.read_text().splitlines()) == 3:
                break
            time.sleep(0.02)
        assert len(started.read_text().splitlines()) == 3
    finally:
        release.touch()


def test_real_git_events_start_background_workers(
    repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = tmp_path / "events"
    worker = tmp_path / "worker"
    worker.write_text(f"#!/bin/sh\nprintf 'event\\n' >> {shlex.quote(str(started))}\n")
    worker.chmod(0o755)
    monkeypatch.setattr(git_hooks.sys, "executable", str(worker))
    manage_hooks(repo, install=True)
    initial = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-qb", "feature")
    git(repo, "commit", "--allow-empty", "-qm", "feature")
    git(repo, "checkout", "-qb", "integration", initial)
    git(repo, "merge", "--no-ff", "-m", "merge", "feature")
    git(repo, "commit", "--amend", "--no-edit", "--allow-empty")
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if started.exists() and len(started.read_text().splitlines()) == 4:
            break
        time.sleep(0.02)
    assert len(started.read_text().splitlines()) == 4


def test_worker_uses_redacted_snapshot_pipeline(
    repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database = tmp_path / "chronos.db"
    monkeypatch.chdir(repo)
    monkeypatch.setenv("CHRONOS_DB_PATH", str(database))
    monkeypatch.setenv("GIT_DIR", str(repo / ".git"))
    monkeypatch.setattr(
        snapshot,
        "collect_environment",
        lambda path: EnvironmentState(
            {"API_KEY": "synthetic-value"}, {"pip": {"demo": "1.0"}}
        ),
    )
    git_hooks.main()
    assert "GIT_DIR" not in os.environ
    with connect(database) as db:
        assert db.execute("SELECT count(*) FROM snapshots").fetchone()[0] == 1
        assert "synthetic-value" not in "\n".join(db.iterdump())


def test_worker_failure_is_silent(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(repo)
    monkeypatch.setattr(
        snapshot, "take_snapshot", Mock(side_effect=RuntimeError("failure"))
    )
    git_hooks.main()


def test_cli_install_uninstall_and_invalid_repository(
    repo: Path, tmp_path: Path
) -> None:
    runner = CliRunner()
    for action in ("install", "uninstall"):
        result = runner.invoke(app, ["git-hook", action, "--repo", str(repo)])
        assert result.exit_code == 0, result.output
        assert "3 Git hooks" in result.output
    result = runner.invoke(app, ["git-hook", "install", "--repo", str(tmp_path)])
    assert result.exit_code == 1

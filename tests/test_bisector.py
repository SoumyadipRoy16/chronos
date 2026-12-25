from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest
from typer.testing import CliRunner

from chronos.cli import app
from chronos.core import bisector
from chronos.core.bisector import (
    BisectError,
    command_arguments,
    execute,
    prepare,
    run_trial,
)


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        text=True,
        capture_output=True,
    ).stdout.strip()


@pytest.fixture
def history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, list[str], str]:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("CHRONOS_DB_PATH", str(tmp_path / "missing.db"))
    repo = tmp_path / "repo with spaces"
    repo.mkdir()
    git(repo, "-c", "init.templateDir=", "init", "-q")
    git(repo, "config", "user.name", "Bisection Test")
    git(repo, "config", "user.email", "bisect@example.invalid")
    git(repo, "config", "commit.gpgsign", "false")
    (repo / "check.py").write_text(
        "from pathlib import Path\n"
        "assert not Path('scratch').exists()\n"
        "Path('scratch').write_text('test artifact')\n"
        "value = int(Path('value').read_text())\n"
        "Path('value').write_text('modified by test')\n"
        "print('TOKEN=synthetic-output-value')\n"
        "raise SystemExit(int(value >= 3))\n"
    )
    commits = []
    for index in range(7):
        (repo / "value").write_text(str(index))
        git(repo, "add", "value", "check.py")
        git(repo, "commit", "-qm", f"Revision {index}")
        commits.append(git(repo, "rev-parse", "HEAD"))
    return repo, commits, shlex.join([sys.executable, "check.py"])


def test_first_bad_preserves_active_tree_index_and_hooks(
    history: tuple[Path, list[str], str], tmp_path: Path
) -> None:
    repo, commits, command = history
    (repo / "value").write_text("staged edit")
    git(repo, "add", "value")
    (repo / "value").write_text("unstaged edit")
    (repo / "untracked").write_text("keep me")
    marker = tmp_path / "hook-fired"
    hooks = repo / ".git/hooks"
    hooks.mkdir()
    hook = hooks / "post-checkout"
    hook.write_text(f"#!/bin/sh\ntouch {shlex.quote(str(marker))}\n")
    hook.chmod(0o755)
    before_index = (repo / ".git/index").read_bytes()
    before_head = git(repo, "rev-parse", "HEAD")
    before_branch = git(repo, "symbolic-ref", "HEAD")
    before_worktrees = git(repo, "worktree", "list", "--porcelain")
    result = execute(prepare(repo, commits[0], commits[-1], command))
    assert result.first_bad == commits[3]
    assert result.message == "Revision 3"
    assert len(result.trials) <= 6
    assert all("synthetic-output-value" not in trial.output for trial in result.trials)
    assert all(trial.output == "[REDACTED]" for trial in result.trials)
    assert (repo / "value").read_text() == "unstaged edit"
    assert (repo / "untracked").read_text() == "keep me"
    assert (repo / ".git/index").read_bytes() == before_index
    assert git(repo, "rev-parse", "HEAD") == before_head
    assert git(repo, "symbolic-ref", "HEAD") == before_branch
    assert git(repo, "worktree", "list", "--porcelain") == before_worktrees
    assert not (repo / "scratch").exists()
    assert not marker.exists()
    assert not git(repo, "for-each-ref", "refs/bisect/")


@pytest.mark.parametrize("term", ["bad", "'bad'"])
def test_completion_wording_across_git_versions(
    history: tuple[Path, list[str], str],
    monkeypatch: pytest.MonkeyPatch,
    term: str,
) -> None:
    """Exercise real bisection with both old and Git 2.56 completion messages."""
    original = bisector.Git.run
    completions = []

    def run(
        self: bisector.Git, *args: str, check: bool = True
    ) -> subprocess.CompletedProcess[str]:
        result = original(self, *args, check=check)
        if args[0] == "bisect":
            result.stdout, count = re.subn(
                r"^([0-9a-f]{40,64}) is the first (?:bad|'bad') commit(?=\n|$)",
                rf"\1 is the first {term} commit",
                result.stdout,
            )
            if count:
                completions.append(result.stdout)
                assert len(completions) == 1, "Repeated an already-complete bisection"
        return result

    monkeypatch.setattr(bisector.Git, "run", run)
    repo, commits, command = history
    before = git(repo, "worktree", "list", "--porcelain")
    result = execute(prepare(repo, commits[0], commits[-1], command))
    assert result.first_bad == commits[3]
    assert len(result.trials) <= 6
    assert len(completions) == 1
    assert git(repo, "worktree", "list", "--porcelain") == before


@pytest.mark.parametrize(
    "command",
    [
        "",
        "pytest && echo yes",
        "TOKEN=value pytest",
        "pytest\necho no",
        "'unclosed",
        "--help",
    ],
)
def test_command_validation(command: str) -> None:
    with pytest.raises(BisectError):
        command_arguments(command)


def test_one_quoted_executable_invocation() -> None:
    assert command_arguments('python -c "print(1); print(2)"') == [
        "python",
        "-c",
        "print(1); print(2)",
    ]


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan"), 3601])
def test_invalid_timeouts(history: tuple[Path, list[str], str], timeout: float) -> None:
    repo, commits, command = history
    with pytest.raises(BisectError):
        prepare(repo, commits[0], commits[-1], command, timeout)


@pytest.mark.parametrize("kind", ["reverse", "same", "missing", "option"])
def test_invalid_ranges_create_no_worktree(
    history: tuple[Path, list[str], str], kind: str
) -> None:
    repo, commits, command = history
    good, bad = {
        "reverse": (commits[-1], commits[0]),
        "same": (commits[0], commits[0]),
        "missing": ("missing-ref", commits[-1]),
        "option": ("--help", commits[-1]),
    }[kind]
    before = git(repo, "worktree", "list", "--porcelain")
    with pytest.raises(BisectError):
        prepare(repo, good, bad, command)
    assert git(repo, "worktree", "list", "--porcelain") == before


@pytest.mark.parametrize("code", [0, 1, 125, 127])
def test_endpoint_or_execution_failures_cleanup(
    history: tuple[Path, list[str], str], code: int
) -> None:
    repo, commits, _ = history
    before = git(repo, "worktree", "list", "--porcelain")
    command = shlex.join([sys.executable, "-c", f"raise SystemExit({code})"])
    with pytest.raises(BisectError):
        execute(prepare(repo, commits[0], commits[-1], command))
    assert git(repo, "worktree", "list", "--porcelain") == before


def test_skip_ambiguity_is_not_a_false_result(
    history: tuple[Path, list[str], str],
) -> None:
    repo, commits, _ = history
    code = (
        "from pathlib import Path; x=int(Path('value').read_text()); "
        "raise SystemExit(0 if x==0 else 1 if x==6 else 125)"
    )
    with pytest.raises(BisectError, match="inconclusive"):
        execute(
            prepare(
                repo, commits[0], commits[-1], shlex.join([sys.executable, "-c", code])
            )
        )
    assert len(git(repo, "worktree", "list").splitlines()) == 1


def test_timeout_terminates_child_and_cleans_worktree(
    history: tuple[Path, list[str], str], tmp_path: Path
) -> None:
    repo, commits, _ = history
    pidfile = tmp_path / "child.pid"
    script = tmp_path / "slow.py"
    script.write_text(
        "import subprocess, sys, time\nfrom pathlib import Path\n"
        "child=subprocess.Popen([sys.executable, '-c', "
        "'import time; time.sleep(30)'])\n"
        f"Path({str(pidfile)!r}).write_text(str(child.pid))\n"
        "time.sleep(30)\n"
    )
    command = shlex.join([sys.executable, str(script)])
    with pytest.raises(BisectError, match="not marked bad"):
        execute(prepare(repo, commits[0], commits[-1], command, timeout=0.4))
    pid = int(pidfile.read_text())
    deadline = time.monotonic() + 3
    while psutil.pid_exists(pid) and time.monotonic() < deadline:
        if psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
            break
        time.sleep(0.02)
    assert (
        not psutil.pid_exists(pid)
        or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    )
    assert len(git(repo, "worktree", "list").splitlines()) == 1


def test_output_is_bounded_and_secret_is_redacted(tmp_path: Path) -> None:
    result = run_trial(
        [sys.executable, "-c", "print('x'*100000)"], tmp_path, "a" * 40, 3
    )
    assert result.output == "Output omitted: size limit exceeded"
    result = run_trial(
        [sys.executable, "-c", "print('API_\\x1b[31mKEY=synthetic-value')"],
        tmp_path,
        "a" * 40,
        3,
    )
    assert result.output == "[REDACTED]"


def test_interrupt_and_partial_creation_cleanup(
    history: tuple[Path, list[str], str], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, commits, command = history
    before = git(repo, "worktree", "list", "--porcelain")

    def interrupt(*args: object) -> bisector.Trial:
        raise KeyboardInterrupt()

    monkeypatch.setattr(bisector, "run_trial", interrupt)
    with pytest.raises(KeyboardInterrupt):
        execute(prepare(repo, commits[0], commits[-1], command))
    assert git(repo, "worktree", "list", "--porcelain") == before
    plan = prepare(repo, commits[0], commits[-1], command)
    original = plan.git.run

    def fail_after_add(
        *args: str, check: bool = True
    ) -> subprocess.CompletedProcess[str]:
        result = original(*args, check=check)
        if args[:2] == ("worktree", "add"):
            raise BisectError("simulated partial creation failure")
        return result

    monkeypatch.setattr(plan.git, "run", fail_after_add)
    with pytest.raises(BisectError, match="partial creation"):
        execute(plan)
    assert git(repo, "worktree", "list", "--porcelain") == before


def test_cleanup_failure_is_reported_and_retained_for_recovery(
    history: tuple[Path, list[str], str], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, commits, command = history
    plan = prepare(repo, commits[0], commits[-1], command)
    original = plan.git.run
    paths = []

    def fail_remove(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        if args[:2] == ("worktree", "remove"):
            paths.append(Path(args[-1]))
            return subprocess.CompletedProcess(args, 1, "", "")
        return original(*args, check=check)

    monkeypatch.setattr(plan.git, "run", fail_remove)
    try:
        with pytest.raises(BisectError, match="cleanup failed"):
            execute(plan)
        assert paths and paths[0].exists()
    finally:
        for path in paths:
            original("worktree", "remove", "--force", str(path))
            shutil.rmtree(path.parent)


def test_cli_confirmation_and_success(history: tuple[Path, list[str], str]) -> None:
    repo, commits, command = history
    args = [
        "bisect",
        "--repo",
        str(repo),
        "--good",
        commits[0],
        "--bad",
        commits[-1],
        "--cmd",
        command,
    ]
    before = git(repo, "worktree", "list", "--porcelain")
    runner = CliRunner()
    declined = runner.invoke(app, args, input="n\n")
    assert declined.exit_code == 0
    assert "cancelled" in declined.output
    assert git(repo, "worktree", "list", "--porcelain") == before
    accepted = runner.invoke(app, args, input="y\n")
    assert accepted.exit_code == 0, accepted.output
    assert commits[3] in accepted.output
    assert "synthetic-output-value" not in accepted.output
    assert "[REDACTED]" in accepted.output


def test_preserves_existing_bisect_session(
    history: tuple[Path, list[str], str],
) -> None:
    repo, commits, command = history
    git(repo, "bisect", "start", "--no-checkout", commits[-1], commits[0])
    log = git(repo, "bisect", "log")
    refs = git(repo, "for-each-ref", "refs/bisect/")
    try:
        assert (
            execute(prepare(repo, commits[0], commits[-1], command)).first_bad
            == commits[3]
        )
        assert git(repo, "bisect", "log") == log
        assert git(repo, "for-each-ref", "refs/bisect/") == refs
    finally:
        git(repo, "bisect", "reset")


def test_bisection_across_merge_history(history: tuple[Path, list[str], str]) -> None:
    repo, commits, command = history
    git(repo, "checkout", "-qb", "side", commits[1])
    (repo / "side-file").write_text("unrelated change")
    git(repo, "add", "side-file")
    git(repo, "commit", "-qm", "Side branch")
    git(repo, "checkout", "--detach", commits[-1])
    git(repo, "merge", "--no-ff", "-qm", "Merge side", "side")
    result = execute(prepare(repo, commits[0], "HEAD", command))
    assert result.first_bad == commits[3]


def test_correlates_recorded_snapshot_drift(
    history: tuple[Path, list[str], str], tmp_path: Path
) -> None:
    from chronos.storage.db import connect, initialize_database

    repo, commits, command = history
    database = initialize_database(tmp_path / "snapshots.db")
    with connect(database) as db:
        for index, sha in enumerate(commits[2:4], 1):
            db.execute(
                "INSERT INTO snapshots(id,timestamp,repo_path,git_commit) "
                "VALUES (?,?,?,?)",
                (index, f"2026-12-2{index}T10:00:00Z", str(repo), sha),
            )
            db.execute(
                "INSERT INTO package_states VALUES (?,?,?,?)",
                (index, "pip", "demo", str(index)),
            )
    result = execute(prepare(repo, commits[0], commits[-1], command), db_path=database)
    assert result.drift is not None
    assert result.drift.packages[0].before == "1"
    assert result.drift.packages[0].after == "2"
    assert "not proof of causation" in result.note

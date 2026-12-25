"""Confirmed test execution in a disposable detached Git worktree."""

from __future__ import annotations

import math
import os
import re
import selectors
import shlex
import shutil
import signal
import sqlite3
import subprocess
import tempfile
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from chronos.core.differ import EnvironmentDiff, compare_timeline
from chronos.security.redactor import REDACTED, redact_text

OUTPUT_LIMIT = 64 * 1024


class BisectError(ValueError):
    """An inconclusive run, invalid input, execution failure, or cleanup failure."""


@dataclass(frozen=True)
class Trial:
    commit: str
    exit_code: int
    output: str


@dataclass
class BisectResult:
    first_bad: str
    message: str
    trials: list[Trial] = field(default_factory=list)
    drift: EnvironmentDiff | None = None
    note: str = (
        "No comparable Chronos snapshots for the first bad commit and its parent."
    )


def command_arguments(command: str) -> list[str]:
    if not command.strip() or REDACTED in command or redact_text(command) != command:
        raise BisectError(
            "Use a nonempty command without inline credentials or redacted text"
        )
    if any(unicodedata.category(char).startswith("C") for char in command):
        raise BisectError("Control characters are not allowed in the test command")
    try:
        args = shlex.split(command)
    except ValueError:
        raise BisectError("Test command has invalid quoting") from None
    if not args or args[0].startswith("-") or "=" in args[0]:
        raise BisectError("Test command must start with an executable")
    if any(arg in {"|", "||", "&&", ";", "&", ">", ">>", "<"} for arg in args):
        raise BisectError(
            "Use one executable or a reviewed test script, not shell operators"
        )
    return args


def _environment() -> dict[str, str]:
    # Inherited Git routing must not point temporary operations at the active index.
    env = {
        key: value for key, value in os.environ.items() if not key.startswith("GIT_")
    }
    env.update(
        {
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_LFS_SKIP_SMUDGE": "1",
            "LC_ALL": "C",
        }
    )
    return env


@dataclass
class Git:
    root: Path
    options: list[str] = field(default_factory=list)
    git_dir: Path | None = None

    def run(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        command = [
            "git",
            "--no-pager",
            "-c",
            f"core.hooksPath={os.devnull}",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "submodule.recurse=false",
            "-c",
            "color.ui=false",
            *self.options,
        ]
        if self.git_dir is not None:
            command.extend([f"--git-dir={self.git_dir}", f"--work-tree={self.root}"])
        command.extend(["-C", str(self.root), *args])
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=15,
                env=_environment(),
            )
        except (OSError, subprocess.SubprocessError):
            raise BisectError(
                "Git operation failed or exceeded its 15-second timeout"
            ) from None
        if check and result.returncode:
            raise BisectError("Git operation failed; verify refs and repository state")
        return result

    def text(self, *args: str) -> str:
        return self.run(*args).stdout.strip()


@dataclass(frozen=True)
class BisectPlan:
    git: Git
    good: str
    bad: str
    args: list[str]
    timeout: float


def prepare(
    repo: Path, good: str, bad: str, command: str, timeout: float = 60
) -> BisectPlan:
    if not math.isfinite(timeout) or not 0 < timeout <= 3600:
        raise BisectError("Timeout must be greater than zero and at most 3600 seconds")
    args = command_arguments(command)
    for ref in (good, bad):
        if not ref or ref.startswith("-") or any(ord(char) < 32 for char in ref):
            raise BisectError("Provide valid good and bad commit references")
    git = Git(repo.expanduser().resolve())
    git.root = Path(git.text("rev-parse", "--show-toplevel"))
    left = git.text("rev-parse", "--verify", "--end-of-options", f"{good}^{{commit}}")
    right = git.text("rev-parse", "--verify", "--end-of-options", f"{bad}^{{commit}}")
    if (
        left == right
        or git.run("merge-base", "--is-ancestor", left, right, check=False).returncode
    ):
        raise BisectError("Good must be a distinct ancestor of bad")
    # Disable repository-local checkout filters as well as hooks. Global/system
    # config is excluded above, so checkout cannot invoke configured smudge tools.
    filters = git.run(
        "config",
        "--name-only",
        "--get-regexp",
        r"^filter\..*\.(smudge|clean|process|required)$",
        check=False,
    )
    if filters.returncode not in (0, 1):
        raise BisectError("Cannot inspect repository checkout filters")
    for key in filters.stdout.splitlines():
        git.options.extend(
            ["-c", f"{key}={'false' if key.endswith('.required') else ''}"]
        )
    return BisectPlan(git, left, right, args, timeout)


def _kill_group(process: subprocess.Popen[bytes]) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def run_trial(args: list[str], worktree: Path, commit: str, timeout: float) -> Trial:
    """Bound elapsed time and retained output; terminate the process group on exit."""
    try:
        process = subprocess.Popen(
            args,
            cwd=worktree,
            env=_environment(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            shell=False,
            start_new_session=True,
        )
    except OSError:
        raise BisectError(
            "Test executable could not be started in the temporary worktree"
        ) from None
    data = bytearray()
    oversized = False
    deadline = time.monotonic() + timeout
    assert process.stdout is not None
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            while selector.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise BisectError(
                        f"Test exceeded {timeout:g}s; bisection aborted, not marked bad"
                    )
                if process.poll() is not None:
                    _kill_group(process)
                for key, _ in selector.select(min(remaining, 0.05)):
                    chunk = os.read(key.fd, 65536)
                    if not chunk:
                        selector.unregister(key.fileobj)
                    elif len(data) + len(chunk) > OUTPUT_LIMIT:
                        oversized = True
                    elif not oversized:
                        data.extend(chunk)
            try:
                code = process.wait(timeout=max(0.001, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                raise BisectError(
                    f"Test exceeded {timeout:g}s; bisection aborted, not marked bad"
                ) from None
    finally:
        _kill_group(process)
        process.wait(timeout=5)
        process.stdout.close()
    if code < 0 or code >= 126:
        raise BisectError(
            f"Test terminated abnormally (exit {code}); bisection aborted"
        )
    output = data.decode("utf-8", errors="replace")
    output = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", output)
    output = "".join(
        char
        for char in output
        if char in "\n\t" or not unicodedata.category(char).startswith("C")
    )
    return Trial(
        commit,
        code,
        "Output omitted: size limit exceeded" if oversized else redact_text(output),
    )


def _checkout(git: Git, commit: str) -> None:
    # Only this run's temporary worktree is ever force-checked-out or cleaned.
    git.run("checkout", "--detach", "--force", commit)
    git.run("clean", "-ffdx")


def execute(plan: BisectPlan, *, db_path: Path | None = None) -> BisectResult:
    """Execute an already-confirmed plan. Callers must obtain user confirmation."""
    temporary = Path(tempfile.mkdtemp(prefix="chronos-bisect-")).resolve()
    worktree = temporary / "worktree"
    registered = False
    trials: list[Trial] = []
    result: BisectResult | None = None
    try:
        plan.git.run(
            "worktree", "add", "--detach", "--no-checkout", str(worktree), plan.bad
        )
        registered = True
        local = Git(worktree, list(plan.git.options))
        local.git_dir = Path(local.text("rev-parse", "--absolute-git-dir"))
        for commit, expected in ((plan.good, "good"), (plan.bad, "bad")):
            _checkout(local, commit)
            trial = run_trial(plan.args, worktree, commit, plan.timeout)
            trials.append(trial)
            valid = (
                trial.exit_code == 0
                if expected == "good"
                else 0 < trial.exit_code < 125
            )
            if not valid:
                raise BisectError(
                    f"The {expected} endpoint did not reproduce its expected result"
                )
        response = local.run("bisect", "start", "--no-checkout", plan.bad, plan.good)
        for _ in range(128):
            first_line = response.stdout.splitlines()[0] if response.stdout else ""
            # Newer Git quotes the bisect term; older versions print bare "bad".
            # Keep matching only the completion line, never commit-message text.
            match = re.fullmatch(
                r"([0-9a-f]{40,64}) is the first (?:bad|'bad') commit", first_line
            )
            if match:
                sha = match[1]
                if sha != local.text("rev-parse", "refs/bisect/bad"):
                    raise BisectError("Git returned inconsistent bisection results")
                result = BisectResult(
                    sha,
                    redact_text(local.text("show", "-s", "--format=%B", sha)),
                    trials,
                )
                break
            commit = local.text("rev-parse", "BISECT_HEAD")
            _checkout(local, commit)
            trial = run_trial(plan.args, worktree, commit, plan.timeout)
            trials.append(trial)
            verdict = (
                "good"
                if trial.exit_code == 0
                else "skip"
                if trial.exit_code == 125
                else "bad"
            )
            response = local.run("bisect", verdict, check=False)
            if response.returncode:
                raise BisectError(
                    "Bisection is inconclusive; skipped commits or inconsistent results"
                )
        else:
            raise BisectError("Bisection exceeded the 128-step limit")
    finally:
        # Worktree add can fail after registration; try removing that exact path too.
        if registered or worktree.exists():
            removed = plan.git.run(
                "worktree", "remove", "--force", str(worktree), check=False
            )
            if removed.returncode:
                raise BisectError(
                    "Temporary worktree cleanup failed; remove it manually with "
                    f"git worktree remove --force {redact_text(str(worktree))}"
                )
        shutil.rmtree(temporary)
    assert result is not None
    try:
        parent = plan.git.text("rev-parse", f"{result.first_bad}^1")
        comparison = compare_timeline(
            f"commit:{parent}",
            f"commit:{result.first_bad}",
            repo=plan.git.root,
            db_path=db_path,
        )
        result.drift = comparison.environment
        result.note = (
            f"Recorded drift: snapshot {comparison.start.id} → {comparison.end.id}. "
            "Observed snapshots are supporting context, not proof of causation."
        )
    except (OSError, ValueError, sqlite3.Error):
        pass
    return result

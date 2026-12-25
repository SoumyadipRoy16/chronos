"""Opt-in, reversible Git hook blocks and a best-effort background collector."""

from __future__ import annotations

import fcntl
import os
import re
import shlex
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

HOOK_NAMES = ("post-checkout", "post-merge", "post-rewrite")
START = b"# >>> chronos-hook >>>"
END = b"# <<< chronos-hook <<<"
HEADER = b"#!/bin/sh\n"
MAX_HOOK_BYTES = 1024 * 1024


@dataclass(frozen=True)
class HookFile:
    path: Path
    content: bytes | None
    mode: int


def git_output(repo: Path, *args: str) -> str:
    """Run only read-only Git discovery commands, without shell interpolation."""
    result = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", *args],
        capture_output=True,
        text=True,
        timeout=5,
        env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
    )
    if result.returncode:
        raise ValueError("Select a non-bare Git working tree with --repo")
    return result.stdout.rstrip("\n")


def hook_directory(repo: Path) -> Path:
    """Honor core.hooksPath, submodules and linked worktrees via Git itself."""
    root = Path(git_output(repo, "--show-toplevel"))
    # --path-format=absolute resolves symlinks, hiding targets we must refuse.
    path = Path(git_output(root, "--git-path", "hooks"))
    return Path(os.path.abspath(root / path))


def validate_directory(directory: Path) -> None:
    if any(path.is_symlink() for path in (directory, *directory.parents)):
        raise ValueError("Refusing a symlinked hooks directory or parent")


def read_hook(path: Path) -> HookFile:
    """Reject links and special files instead of changing their targets."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return HookFile(path, None, 0o755)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(f"Refusing linked or non-regular hook: {path.name}")
    if info.st_size > MAX_HOOK_BYTES:
        raise ValueError(f"Hook is too large to edit safely: {path.name}")
    with path.open("rb") as stream:
        content = stream.read(MAX_HOOK_BYTES + 1)
    if len(content) > MAX_HOOK_BYTES or b"\0" in content:
        raise ValueError(f"Hook is not a supported text script: {path.name}")
    return HookFile(path, content, stat.S_IMODE(info.st_mode))


def block_span(content: bytes) -> tuple[int, int] | None:
    """Require exactly one complete, line-delimited block; fail closed otherwise."""
    if START not in content and END not in content:
        return None
    pattern = re.compile(
        rb"(?m)^" + re.escape(START) + rb"\n.*?^" + re.escape(END) + rb"\n",
        re.DOTALL,
    )
    match = pattern.search(content)
    if content.count(START) != 1 or content.count(END) != 1 or match is None:
        raise ValueError("Malformed Chronos hook markers; repair them manually")
    return match.span()


def _shell_script(content: bytes) -> None:
    if not content:
        return
    first = content.splitlines()[0]
    try:
        words = (
            shlex.split(first.decode("utf-8")[2:]) if first.startswith(b"#!") else []
        )
    except (UnicodeError, ValueError):
        words = []
    if words and Path(words[0]).name == "env":
        words = words[1:]
    # No interpreter flags: e.g. sh -e could change the appended block's behavior.
    if len(words) != 1 or Path(words[0]).name not in {
        "sh",
        "bash",
        "zsh",
        "dash",
        "ksh",
    }:
        raise ValueError("Existing hook needs a plain sh/bash/zsh/ksh shebang")
    if b"\r" in content:
        raise ValueError("Convert hook line endings to LF before installing")


def _block(original: HookFile) -> bytes:
    created = original.content is None
    newline = bool(original.content and not original.content.endswith(b"\n"))
    worker = shlex.quote(sys.executable) + " -m chronos.core.git_hooks"
    return (
        f"{START.decode()}\n"
        f"# chronos-original: {original.mode:04o} {int(created)} {int(newline)}\n"
        "# Best effort: an earlier exit/exec in a user hook bypasses this block.\n"
        "_chronos_git_hook_status=$?\n"
        f"(nohup {worker} </dev/null >/dev/null 2>&1 &)\n"
        '(exit "$_chronos_git_hook_status")\n'
        f"{END.decode()}\n"
    ).encode()


def _remove(original: HookFile) -> HookFile:
    content = original.content or b""
    span = block_span(content)
    if span is None:
        return original
    start, end = span
    metadata = re.search(
        rb"(?m)^# chronos-original: ([0-7]{4}) ([01]) ([01])$", content[start:end]
    )
    if metadata is None:
        raise ValueError("Chronos block metadata is missing; preserve it for uninstall")
    mode, created, newline = (int(value, 8) for value in metadata.groups())
    if newline:
        if start == 0 or content[start - 1 : start] != b"\n":
            raise ValueError("Chronos block separator was edited; repair it manually")
        start -= 1
    remaining = content[:start] + content[end:]
    if created and remaining == HEADER:
        return HookFile(original.path, None, mode)
    restored_mode = mode if original.mode == (mode | 0o111) else original.mode
    return HookFile(original.path, remaining, restored_mode)


def _write(file: HookFile) -> None:
    if file.content is None:
        file.path.unlink(missing_ok=True)
        return
    fd, name = tempfile.mkstemp(prefix=".chronos-", dir=file.path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(file.content)
            os.fchmod(stream.fileno(), file.mode)
        os.replace(name, file.path)
    finally:
        Path(name).unlink(missing_ok=True)


def manage_hooks(repo: Path, *, install: bool) -> list[str]:
    """Preflight every hook, then edit atomically per file with rollback on failure."""
    directory = hook_directory(repo)
    validate_directory(directory)
    if not directory.exists() and not install:
        return []
    directory.mkdir(parents=True, exist_ok=True)
    # Keep the lock file: unlinking it would allow two different locks concurrently.
    lock_path = directory / ".chronos-hook.lock"
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        originals = [read_hook(directory / name) for name in HOOK_NAMES]
        plans: list[tuple[HookFile, HookFile]] = []
        for original in originals:
            content = original.content or b""
            span = block_span(content)
            if install:
                if span is not None:
                    # Validate metadata even on repeat installs, without rewriting it.
                    _remove(original)
                    continue
                _shell_script(content)
                base = HEADER if original.content is None else content
                separator = b"\n" if base and not base.endswith(b"\n") else b""
                updated = HookFile(
                    original.path,
                    base + separator + _block(original),
                    original.mode | 0o111,
                )
            else:
                updated = _remove(original)
            if updated != original:
                plans.append((original, updated))
        completed: list[tuple[HookFile, HookFile]] = []
        try:
            for original, updated in plans:
                if read_hook(original.path) != original:
                    raise ValueError("Hook changed during installation; retry")
                _write(updated)
                completed.append((original, updated))
        except (OSError, ValueError):
            for original, updated in reversed(completed):
                if read_hook(updated.path) == updated:
                    _write(original)
            raise
    return [updated.path.name for _, updated in plans]


def main() -> None:
    """Called in a detached shell job: no stdin, output, or model requests."""
    try:
        root = Path(git_output(Path.cwd(), "--show-toplevel"))
        local_variables = git_output(root, "--local-env-vars").splitlines()
        # Git exports repository-specific variables to hooks. Resolve the real
        # working tree first, then avoid stale index/GIT_DIR values in collectors.
        for name in local_variables:
            os.environ.pop(name, None)
        from chronos.core.snapshot import take_snapshot

        take_snapshot(root)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    except Exception:
        # Background collection must not interfere with the user's Git command.
        pass


if __name__ == "__main__":
    main()

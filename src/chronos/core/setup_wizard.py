"""Previewable, opt-in startup profile installation with private backups."""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import psutil
import typer
from rich.console import Console

from chronos.core.doctor import diagnose, render_checks
from chronos.core.file_lock import file_lock
from chronos.core.git_hooks import manage_hooks, validate_directory
from chronos.core.hooks import render_hook
from chronos.core.setup import initialize
from chronos.storage.db import get_db_path

START = "# >>> chronos-shell-hook >>>"
END = "# <<< chronos-shell-hook <<<"
MAX_PROFILE_BYTES = 1024 * 1024


@dataclass(frozen=True)
class Profile:
    path: Path
    content: bytes | None
    mode: int


@dataclass(frozen=True)
class SetupPlan:
    shell: str
    original: Profile
    updated: bytes
    block: str


def detect_shell() -> str:
    """Prefer the nearest shell ancestor over the user's login-shell setting."""
    try:
        for process in psutil.Process().parents():
            name = process.name().lower().removesuffix(".exe")
            if name in {"bash", "zsh", "fish", "pwsh", "powershell"}:
                return name
    except (psutil.Error, OSError):
        pass
    name = Path(os.environ.get("SHELL", "")).name
    if name in {"bash", "zsh", "fish", "pwsh", "powershell"}:
        return name
    raise ValueError("Cannot detect a supported shell; specify --shell")


def profile_path(shell: str) -> Path:
    if shell == "bash":
        return Path.home() / ".bashrc"
    if shell == "zsh":
        return Path(os.environ.get("ZDOTDIR", str(Path.home()))) / ".zshrc"
    if shell == "fish":
        base = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config")))
        return base / "fish/config.fish"
    if shell in {"powershell", "pwsh"}:
        executable = shutil.which(shell)
        if executable is None:
            raise ValueError("PowerShell is unavailable; specify its --profile path")
        result = subprocess.run(
            [
                executable,
                "-NoLogo",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
                "[Console]::Write($PROFILE.CurrentUserCurrentHost)",
            ],
            capture_output=True,
            encoding="utf-8-sig",
            timeout=5,
            check=True,
        )
        path = Path(result.stdout.strip())
        if not path.is_absolute() or "\n" in str(path) or "\0" in str(path):
            raise ValueError("Cannot determine PowerShell profile; specify --profile")
        return path
    raise ValueError("Choose bash, zsh, fish, pwsh, or powershell")


def read_profile(path: Path) -> Profile:
    validate_directory(path.parent)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return Profile(path, None, 0o600)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Refusing a linked or non-regular startup profile")
    if info.st_size > MAX_PROFILE_BYTES:
        raise ValueError("Startup profile is too large to edit safely")
    with path.open("rb") as stream:
        content = stream.read(MAX_PROFILE_BYTES + 1)
    if len(content) > MAX_PROFILE_BYTES:
        raise ValueError("Startup profile is too large to edit safely")
    return Profile(path, content, stat.S_IMODE(info.st_mode))


def prepare(shell: str | None = None, profile: Path | None = None) -> SetupPlan:
    selected = shell or detect_shell()
    hook = render_hook(selected)  # Validate even when a profile override is supplied.
    path = Path(os.path.abspath((profile or profile_path(selected)).expanduser()))
    original = read_profile(path)
    raw = original.content or b""
    encoding = (
        "utf-8-sig" if not raw and selected in {"pwsh", "powershell"} else "utf-8"
    )
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16"
    elif raw.startswith(b"\xef\xbb\xbf"):
        encoding = "utf-8-sig"
    try:
        text = raw.decode(encoding)
    except UnicodeError as exc:
        raise ValueError("Profile must be UTF-8 or BOM-marked UTF-16") from exc
    if "\0" in text:
        raise ValueError("Refusing a binary startup profile")
    newline = "\r\n" if "\r\n" in text else "\n"
    block = f"{START}\n{hook.rstrip()}\n{END}\n".replace("\n", newline)
    pattern = re.compile(
        r"(?m)^" + re.escape(START) + r"\r?\n.*?^" + re.escape(END) + r"(?:\r?\n|\Z)",
        re.DOTALL,
    )
    if START in text or END in text:
        match = pattern.search(text)
        if text.count(START) != 1 or text.count(END) != 1 or match is None:
            raise ValueError(
                "Malformed or duplicate Chronos profile markers; repair manually"
            )
        text = text[: match.start()] + block + text[match.end() :]
    else:
        separator = newline if text and not text.endswith("\n") else ""
        text += separator + block
    # Preserve the original byte order, including UTF-16 big endian profiles.
    if encoding == "utf-16":
        codec = "utf-16-le" if raw.startswith(b"\xff\xfe") else "utf-16-be"
        updated = raw[:2] + text.encode(codec)
    else:
        updated = text.encode(encoding)
    return SetupPlan(selected, original, updated, block)


def install_profile(plan: SetupPlan) -> Path | None:
    """Check the preview still applies; backup exclusively, then replace atomically."""
    original = plan.original
    path = original.path
    validate_directory(path.parent)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with file_lock(path.with_name(path.name + ".chronos.lock")):
        if read_profile(path) != original:
            raise ValueError("Startup profile changed after preview; run setup again")
        if plan.updated == original.content:
            return None
        backup = None
        if original.content is not None:
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
            backup = path.with_name(f"{path.name}.{stamp}.bak")
            fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(original.content)
                stream.flush()
                os.fsync(stream.fileno())
        fd, temporary = tempfile.mkstemp(prefix=".chronos-profile-", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(plan.updated)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, original.mode)
            if read_profile(path) != original:
                raise ValueError("Startup profile changed during installation; retry")
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)
    return backup


def run_setup(
    *,
    repo: Path | None,
    dry_run: bool,
    yes: bool,
    shell: str | None = None,
    profile: Path | None = None,
) -> bool:
    """Show the complete edit before initialization or any filesystem mutation."""
    plan = prepare(shell, profile)
    console = Console()
    console.print(
        f"Shell: {plan.shell}\nStartup file: {plan.original.path}", markup=False
    )
    console.print("Exact managed block:")
    console.print(plan.block, markup=False, highlight=False, soft_wrap=True)
    console.print("Initialize missing local database/config; run doctor after setup.")
    if repo is not None:
        console.print(f"Optional Git hooks: {repo}", markup=False)
    if dry_run:
        console.print("Dry run: no files changed.")
        return True
    if not yes and not typer.confirm(
        "Apply shell setup (existing profile gets a .bak backup)?"
    ):
        console.print("Setup cancelled; no files changed.")
        return True
    backup = install_profile(plan)
    if (
        not get_db_path().exists()
        or not (Path.home() / ".chronos/config.toml").exists()
    ):
        initialize()
    if backup:
        console.print(f"Backup: {backup}", markup=False)
    if repo is not None and (
        yes or typer.confirm("Install Chronos Git hooks in this repository?")
    ):
        manage_hooks(repo, install=True)
    console.print("Profile ready. Open a new shell to activate the hook.")
    checks = diagnose(repo or Path("."))
    render_checks(checks, console)
    return not any(check.status == "FAIL" for check in checks)

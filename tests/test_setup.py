from __future__ import annotations

import os
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from chronos.cli import app
from chronos.core import setup_wizard as wizard


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("CHRONOS_DB_PATH", str(tmp_path / ".chronos/chronos.db"))
    monkeypatch.delenv("ZDOTDIR", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr(wizard, "diagnose", Mock(return_value=[]))
    return tmp_path


def test_dry_run_and_decline_never_write(home: Path) -> None:
    runner = CliRunner()
    for flags, answer in [(["--dry-run", "--yes"], None), ([], "n\n")]:
        result = runner.invoke(app, ["setup", "--shell", "bash", *flags], input=answer)
        assert result.exit_code == 0, result.output
        assert wizard.START in result.output
        assert wizard.END in result.output
        assert list(home.iterdir()) == []


@pytest.mark.parametrize("shell", ["bash", "zsh", "fish", "powershell", "pwsh"])
def test_backup_and_idempotence(home: Path, shell: str) -> None:
    profile = home / "profile"
    original = b"# personal settings\r\necho hello\r\n"
    profile.write_bytes(original)
    profile.chmod(0o640)
    args = ["setup", "--shell", shell, "--profile", str(profile), "--yes"]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    backups = list(home.glob("profile.*.bak"))
    assert len(backups) == 1
    assert backups[0].read_bytes() == original
    if os.name != "nt":
        assert backups[0].stat().st_mode & 0o777 == 0o600
        assert profile.stat().st_mode & 0o777 == 0o640
    after = profile.read_bytes()
    assert after.startswith(original)
    assert after.count(wizard.START.encode()) == 1
    assert b"\n" not in after.replace(b"\r\n", b"")
    config = home / ".chronos/config.toml"
    config.write_text("# preserve custom config\n")
    assert CliRunner().invoke(app, args).exit_code == 0
    assert profile.read_bytes() == after
    assert list(home.glob("profile.*.bak")) == backups
    assert config.read_text() == "# preserve custom config\n"


@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16", "utf-16-be"])
def test_preserves_encoding_and_surrounding_content(home: Path, encoding: str) -> None:
    profile = home / "profile"
    text = "# caf\u00e9\n"
    raw = text.encode(encoding)
    if encoding == "utf-16-be":
        raw = b"\xfe\xff" + raw
    profile.write_bytes(raw)
    first = wizard.prepare("powershell", profile)
    wizard.install_profile(first)
    assert profile.read_bytes().startswith(raw)
    assert wizard.prepare("powershell", profile).updated == profile.read_bytes()


def test_updates_only_managed_block(home: Path) -> None:
    profile = home / ".bashrc"
    before = f"# before\n{wizard.START}\n# old hook\n{wizard.END}\n# after\n"
    profile.write_text(before)
    plan = wizard.prepare("bash")
    backup = wizard.install_profile(plan)
    assert backup is not None and backup.read_text() == before
    assert profile.read_text().startswith("# before\n" + wizard.START)
    assert profile.read_text().endswith(wizard.END + "\n# after\n")
    assert "# old hook" not in profile.read_text()


@pytest.mark.parametrize(
    "content",
    [
        wizard.START,
        wizard.END,
        wizard.START + "\n" + wizard.START + "\n" + wizard.END,
        "echo " + wizard.START + "\n" + wizard.END + "\n",
        "\0binary",
    ],
)
def test_malformed_profiles_fail_before_init(home: Path, content: str) -> None:
    profile = home / ".bashrc"
    profile.write_text(content)
    result = CliRunner().invoke(app, ["setup", "--shell", "bash", "--yes"])
    assert result.exit_code == 1
    assert profile.read_text() == content
    assert not (home / ".chronos").exists()
    assert not list(home.glob("*.bak"))


@pytest.mark.parametrize("kind", ["symlink", "hardlink", "directory", "parent"])
def test_refuses_unsafe_targets(home: Path, kind: str) -> None:
    target = home / "target"
    target.write_text("personal\n")
    profile = home / ".bashrc"
    if kind == "symlink":
        profile.symlink_to(target)
    elif kind == "hardlink":
        os.link(target, profile)
    elif kind == "directory":
        profile.mkdir()
    else:
        directory = home / "real"
        directory.mkdir()
        link = home / "link"
        link.symlink_to(directory, target_is_directory=True)
        profile = link / "profile"
    with pytest.raises(ValueError):
        wizard.prepare("bash", profile)
    assert target.read_text() == "personal\n"


def test_preview_race_and_replace_failure(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = home / ".bashrc"
    profile.write_text("original\n")
    plan = wizard.prepare("bash")
    profile.write_text("concurrent edit\n")
    with pytest.raises(ValueError, match="changed"):
        wizard.install_profile(plan)
    assert not list(home.glob("*.bak"))
    plan = wizard.prepare("bash")
    monkeypatch.setattr(wizard.os, "replace", Mock(side_effect=OSError("disk failure")))
    with pytest.raises(OSError):
        wizard.install_profile(plan)
    assert profile.read_text() == "concurrent edit\n"
    assert next(home.glob("*.bak")).read_text() == "concurrent edit\n"
    assert not list(home.glob(".chronos-profile-*"))


def test_backup_failure_prevents_edit(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = home / ".bashrc"
    profile.write_text("original\n")
    plan = wizard.prepare("bash")
    real_open = os.open

    def fail_backup(path: Path, flags: int, *args: object, **kwargs: object) -> int:
        if str(path).endswith(".bak"):
            raise OSError("backup unavailable")
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(wizard.os, "open", fail_backup)
    with pytest.raises(OSError, match="backup"):
        wizard.install_profile(plan)
    assert profile.read_text() == "original\n"


@pytest.mark.parametrize(
    "yes,answer,installed",
    [(True, None, True), (False, "y\nn\n", False), (False, "y\ny\n", True)],
)
def test_optional_git_hooks(
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    yes: bool,
    answer: str | None,
    installed: bool,
) -> None:
    manage = Mock()
    monkeypatch.setattr(wizard, "manage_hooks", manage)
    args = ["setup", "--shell", "bash", "--repo", str(home)]
    result = CliRunner().invoke(app, [*args, *(["--yes"] if yes else [])], input=answer)
    assert result.exit_code == 0, result.output
    assert manage.called == installed
    if installed:
        manage.assert_called_once_with(home, install=True)
    wizard.diagnose.assert_called_once_with(home)


def test_dry_run_repo_does_not_call_services(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manage = Mock()
    monkeypatch.setattr(wizard, "manage_hooks", manage)
    result = CliRunner().invoke(
        app, ["setup", "--shell", "fish", "--repo", str(home), "--dry-run"]
    )
    assert result.exit_code == 0
    manage.assert_not_called()
    wizard.diagnose.assert_not_called()
    assert list(home.iterdir()) == []


def test_detect_shell_and_custom_paths(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        wizard.psutil,
        "Process",
        lambda: SimpleNamespace(
            parents=lambda: [SimpleNamespace(name=lambda: "pwsh.exe")]
        ),
    )
    assert wizard.detect_shell() == "pwsh"
    monkeypatch.setenv("ZDOTDIR", str(home / "zsh"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / "config"))
    assert wizard.profile_path("zsh") == home / "zsh/.zshrc"
    assert wizard.profile_path("fish") == home / "config/fish/config.fish"


def test_powershell_profile_query(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    profile = home / "redirected Documents/Microsoft.PowerShell_profile.ps1"
    monkeypatch.setattr(wizard.shutil, "which", lambda _: "pwsh")
    run = Mock(return_value=SimpleNamespace(stdout=str(profile)))
    monkeypatch.setattr(wizard.subprocess, "run", run)
    assert wizard.profile_path("pwsh") == profile
    args = run.call_args.args[0]
    assert "-NoProfile" in args and "$PROFILE.CurrentUserCurrentHost" in args[-1]
    assert run.call_args.kwargs["timeout"] == 5
    run.side_effect = subprocess.TimeoutExpired("pwsh", 5)
    with pytest.raises(subprocess.TimeoutExpired):
        wizard.profile_path("pwsh")


def test_existing_db_config_are_not_reinitialized(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wizard.initialize()
    initialize = Mock(side_effect=AssertionError("unnecessary initialization"))
    monkeypatch.setattr(wizard, "initialize", initialize)
    result = CliRunner().invoke(app, ["setup", "--shell", "bash", "--yes"])
    assert result.exit_code == 0, result.output
    initialize.assert_not_called()


def test_doctor_failures_propagate(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from chronos.core.doctor import Check

    monkeypatch.setattr(
        wizard, "diagnose", lambda _: [Check("Database", "FAIL", "Repair needed")]
    )
    result = CliRunner().invoke(app, ["setup", "--shell", "bash", "--yes"])
    assert result.exit_code == 1
    assert "Repair needed" in result.output
    assert (home / ".bashrc").exists()


def test_new_powershell_profile_has_utf8_bom(home: Path) -> None:
    plan = wizard.prepare("pwsh", home / "profile.ps1")
    assert plan.updated.startswith(b"\xef\xbb\xbf")
    assert wizard.install_profile(plan) is None
    assert not list(home.glob("*.bak"))


def test_shell_fallback_and_unsupported(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        wizard.psutil, "Process", lambda: SimpleNamespace(parents=lambda: [])
    )
    monkeypatch.setenv("SHELL", "/usr/bin/fish")
    assert wizard.detect_shell() == "fish"
    monkeypatch.setenv("SHELL", "/usr/bin/unknown")
    with pytest.raises(ValueError, match="--shell"):
        wizard.detect_shell()
    result = CliRunner().invoke(app, ["setup", "--shell", "unknown", "--yes"])
    assert result.exit_code != 0
    assert list(home.iterdir()) == []


def test_linked_lock_is_refused(home: Path) -> None:
    profile = home / ".bashrc"
    profile.write_text("original\n")
    target = home / "private"
    target.write_text("untouched\n")
    profile.with_name(".bashrc.chronos.lock").symlink_to(target)
    with pytest.raises(ValueError, match="lock"):
        wizard.install_profile(wizard.prepare("bash"))
    assert target.read_text() == "untouched\n"
    assert profile.read_text() == "original\n"

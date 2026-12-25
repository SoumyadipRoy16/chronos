from __future__ import annotations

import json
import os
import plistlib
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from chronos.cli import app
from chronos.core import doctor, service


@pytest.fixture
def sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("APPDATA", str(home / "AppData/Roaming"))
    monkeypatch.setenv("CHRONOS_DB_PATH", str(home / "data/db.sqlite"))
    repo = tmp_path / "my repo"
    repo.mkdir()
    return repo


def manager(monkeypatch: pytest.MonkeyPatch, system: str) -> Mock:
    monkeypatch.setattr(service.platform, "system", lambda: system)
    monkeypatch.setattr(service.os, "getuid", lambda: 1234, raising=False)
    run = Mock(
        return_value=subprocess.CompletedProcess(
            [], 0, "active\n" if system == "Linux" else "\tstate = running\n", ""
        )
    )
    monkeypatch.setattr(service.subprocess, "run", run)
    return run


@pytest.mark.parametrize("system", ["Linux", "Darwin", "Windows"])
def test_install_idempotent_status_uninstall(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch, system: str
) -> None:
    run = manager(monkeypatch, system)
    plan = service.plan_service(sandbox)
    assert service.service_status(plan).state == "not-installed"
    assert not plan.path.parent.exists()
    run.assert_not_called()
    service.manage_service(plan, "install")
    assert plan.path.read_bytes() == plan.content
    before = plan.path.stat().st_mtime_ns
    service.manage_service(plan, "install")
    assert plan.path.stat().st_mtime_ns == before
    assert service.service_status(plan).state == (
        "configured" if system == "Windows" else "active"
    )
    calls = [c.args[0] for c in run.call_args_list]
    if system == "Linux":
        assert [
            "systemctl",
            "--user",
            "enable",
            "--now",
            plan.name + ".service",
        ] in calls
        assert not any("restart" in c for c in calls)
    elif system == "Darwin":
        assert calls.count(["launchctl", "bootstrap", "gui/1234", str(plan.path)]) == 1
    else:
        run.assert_not_called()
        assert plan.metadata.parent != plan.path.parent
        assert list(plan.path.parent.iterdir()) == [plan.path]
    unrelated = plan.path.parent / "user-file"
    unrelated.write_text("preserve")
    service.manage_service(plan, "uninstall")
    assert not plan.path.exists() and not plan.metadata.exists()
    assert unrelated.read_text() == "preserve"
    run.reset_mock()
    assert "absent" in service.manage_service(plan, "uninstall")
    run.assert_not_called()


@pytest.mark.parametrize("system", ["Linux", "Darwin", "Windows"])
@pytest.mark.parametrize("action", ["install", "uninstall", "status"])
def test_dry_run_no_mutation_or_manager(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch, system: str, action: str
) -> None:
    run = manager(monkeypatch, system)
    plan = service.plan_service(sandbox, 45)
    before = set(sandbox.parent.rglob("*"))
    output = service.manage_service(plan, action, dry_run=True)
    if action == "install":
        assert plan.content.decode() in output
    assert set(sandbox.parent.rglob("*")) == before
    run.assert_not_called()


@pytest.mark.parametrize("system", ["Linux", "Darwin", "Windows"])
def test_changed_interval_and_existing_dry_run(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch, system: str
) -> None:
    run = manager(monkeypatch, system)
    plan = service.plan_service(sandbox)
    service.manage_service(plan, "install")
    run.reset_mock()
    updated = service.plan_service(sandbox, 60)
    assert updated.path == plan.path
    assert plan.content.decode() in service.manage_service(
        updated, "uninstall", dry_run=True
    )
    run.assert_not_called()
    service.manage_service(updated, "install")
    assert updated.path.read_bytes() == updated.content
    calls = [c.args[0] for c in run.call_args_list]
    if system == "Linux":
        assert ["systemctl", "--user", "restart", plan.name + ".service"] in calls
    elif system == "Darwin":
        stop = ["launchctl", "bootout", "gui/1234/" + plan.name]
        start = ["launchctl", "bootstrap", "gui/1234", str(plan.path)]
        assert calls.index(stop) < calls.index(start)


@pytest.mark.parametrize("kind", ["unmanaged", "modified", "metadata", "hardlink"])
def test_preserve_foreign_or_modified_files(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    run = manager(monkeypatch, "Linux")
    plan = service.plan_service(sandbox)
    if kind == "unmanaged":
        plan.path.parent.mkdir(parents=True)
        plan.path.write_text("user service")
    else:
        service.manage_service(plan, "install")
        if kind == "modified":
            plan.path.write_text("user modified service")
        elif kind == "metadata":
            plan.metadata.write_text("[]")
        else:
            os.link(plan.path, plan.path.with_suffix(".linked"))
    before = plan.path.read_bytes()
    run.reset_mock()
    for action in ("install", "uninstall", "status"):
        with pytest.raises(ValueError):
            service.manage_service(plan, action)
    assert plan.path.read_bytes() == before
    run.assert_not_called()


@pytest.mark.parametrize("bad", ["traversal", "symlink", "newline", "credentials"])
def test_reject_unsafe_paths(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch, bad: str
) -> None:
    manager(monkeypatch, "Linux")
    path = sandbox / ".." / "repo"
    if bad == "symlink":
        path = sandbox.parent / "link"
        path.symlink_to(sandbox, target_is_directory=True)
    elif bad == "newline":
        path = sandbox / "new\nExecStart=bad"
    elif bad == "credentials":
        path = sandbox / "TOKEN=private-value"
    with pytest.raises(ValueError):
        service.plan_service(path)


def test_destination_symlink(sandbox: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run = manager(monkeypatch, "Linux")
    plan = service.plan_service(sandbox)
    plan.path.parent.mkdir(parents=True)
    target = sandbox / "untouched"
    target.write_text("user data")
    plan.path.symlink_to(target)
    with pytest.raises(ValueError):
        service.manage_service(plan, "install")
    assert target.read_text() == "user data"
    run.assert_not_called()


@pytest.mark.parametrize("system", ["Linux", "Darwin"])
@pytest.mark.parametrize(
    "error", [FileNotFoundError(), subprocess.TimeoutExpired("manager", 10)]
)
def test_manager_failure_retains_retryable_files(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch, system: str, error: Exception
) -> None:
    run = manager(monkeypatch, system)
    plan = service.plan_service(sandbox)
    run.side_effect = error
    with pytest.raises(ValueError):
        service.manage_service(plan, "install")
    assert plan.path.exists() and plan.metadata.exists()
    assert service.service_status(plan).state == "unknown"
    with pytest.raises(ValueError):
        service.manage_service(plan, "uninstall")
    assert plan.path.exists()


def test_definition_escaping_and_no_environment_credentials(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("API_KEY", "private-value")
    manager(monkeypatch, "Linux")
    repo = sandbox / 'with $name %n "quotes"'
    plan = service.plan_service(repo)
    assert "$$name" in plan.content.decode() and "%%n" in plan.content.decode()
    assert '\\"quotes\\"' in plan.content.decode()
    assert "private-value" not in plan.content.decode()
    manager(monkeypatch, "Darwin")
    plist = plistlib.loads(service.plan_service(repo).content)
    assert str(repo) in plist["ProgramArguments"]
    assert plist["KeepAlive"] is False
    assert set(plist["EnvironmentVariables"]) == {"CHRONOS_DB_PATH"}
    manager(monkeypatch, "Windows")
    with pytest.raises(ValueError):
        service.plan_service(repo)
    windows = service.plan_service(sandbox).content.decode()
    assert 'start "Chronos watcher" /min' in windows
    assert str(sandbox) in windows


@pytest.mark.parametrize("interval", [0, 4, True, 1.5, 86401])
def test_invalid_interval(sandbox: Path, interval: int) -> None:
    with pytest.raises(ValueError):
        service.plan_service(sandbox, interval)


def test_doctor_and_cli(sandbox: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run = manager(monkeypatch, "Linux")
    assert doctor.check_service(sandbox).status == "SKIP"
    runner = CliRunner()
    preview = runner.invoke(
        app, ["service", "install", "--repo", str(sandbox), "--dry-run"]
    )
    assert preview.exit_code == 0 and "ExecStart=" in preview.stdout
    run.assert_not_called()
    installed = runner.invoke(app, ["service", "install", "--repo", str(sandbox)])
    assert installed.exit_code == 0, installed.output
    assert doctor.check_service(sandbox).status == "OK"
    run.return_value = subprocess.CompletedProcess([], 0, "inactive\n", "")
    assert doctor.check_service(sandbox).status == "WARN"
    result = runner.invoke(app, ["service", "status", "--repo", str(sandbox)])
    assert "inactive" in result.stdout
    run.return_value = subprocess.CompletedProcess([], 1, "TOKEN=private-value", "")
    result = runner.invoke(app, ["service", "uninstall", "--repo", str(sandbox)])
    assert result.exit_code == 1
    assert "private-value" not in result.output
    assert service.plan_service(sandbox).path.exists()


def test_status_does_not_depend_on_install_interval(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager(monkeypatch, "Linux")
    service.manage_service(service.plan_service(sandbox, 90), "install")
    assert service.service_status(service.plan_service(sandbox)).state == "active"
    assert doctor.check_service(sandbox).status == "OK"
    metadata = service.plan_service(sandbox).metadata
    assert json.loads(metadata.read_text())["repo"] == str(sandbox)


def test_manager_calls_bounded_without_shell(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = manager(monkeypatch, "Linux")
    service.manage_service(service.plan_service(sandbox), "install")
    for call in run.call_args_list:
        assert call.kwargs["shell"] is False
        assert 0 < call.kwargs["timeout"] <= 10
        assert call.kwargs["stdin"] == subprocess.DEVNULL
        assert call.args[0][:2] == ["systemctl", "--user"]


def test_mac_not_loaded_and_retry(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = manager(monkeypatch, "Darwin")
    plan = service.plan_service(sandbox)
    service.manage_service(plan, "install")

    def response(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args, 113 if args[1] == "print" else 0, "", ""
        )

    run.reset_mock()
    run.side_effect = response
    assert service.service_status(plan).state == "not-loaded"
    service.manage_service(plan, "install")
    assert any(c.args[0][1] == "bootstrap" for c in run.call_args_list)
    run.reset_mock()
    service.manage_service(plan, "uninstall")
    assert not any(c.args[0][1] == "bootout" for c in run.call_args_list)


@pytest.mark.parametrize("existing", [True, False])
def test_failed_metadata_write_rolls_back(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch, existing: bool
) -> None:
    run = manager(monkeypatch, "Linux")
    old = service.plan_service(sandbox)
    if existing:
        service.manage_service(old, "install")
    updated = service.plan_service(sandbox, 60)
    write = service._write

    def fail_metadata(path: Path, content: bytes) -> None:
        if path == updated.metadata:
            raise OSError("synthetic failure")
        write(path, content)

    monkeypatch.setattr(service, "_write", fail_metadata)
    run.reset_mock()
    with pytest.raises(OSError):
        service.manage_service(updated, "install")
    assert service._owned(old) == (old.content if existing else None)
    assert not any(c.args[0][2] in {"enable", "restart"} for c in run.call_args_list)


def test_different_repositories_get_distinct_names(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager(monkeypatch, "Linux")
    first = service.plan_service(sandbox)
    second = service.plan_service(sandbox.parent / "other" / sandbox.name)
    assert first.name != second.name


def test_doctor_includes_service(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager(monkeypatch, "Linux")
    monkeypatch.setattr(doctor, "check_git_hooks", lambda repo: [])
    monkeypatch.setattr(
        doctor,
        "check_ollama",
        lambda **kwargs: doctor.Check("Ollama", "SKIP", "offline"),
    )
    assert any(check.name == "Watcher service" for check in doctor.diagnose(sandbox))

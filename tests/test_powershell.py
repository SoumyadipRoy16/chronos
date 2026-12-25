from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from chronos.cli import app
from chronos.collectors import shell_collector
from chronos.collectors.shell_collector import ingest_history, parse_history
from chronos.core.hooks import render_hook
from chronos.storage.db import connect


def test_psreadline_multiline_and_partial_records() -> None:
    text = '\ufeffGet-Date\r\nWrite-Output @"`\r\nhello`\r\n"@\r\nunfinished`\r\n'
    assert [e.command for e in parse_history(text, "powershell")] == [
        "Get-Date",
        'Write-Output @"\nhello\n"@',
    ]
    assert parse_history("incomplete", "powershell") == []
    assert [e.command for e in parse_history("echo ``\nnext\n", "powershell")] == [
        "echo `\nnext"
    ]


def test_history_redaction_idempotence_and_append(tmp_path: Path) -> None:
    history = tmp_path / "ConsoleHost_history.txt"
    database = tmp_path / "history.db"
    history.write_text(
        'Get-Date\n$env:TOKEN = @"`\nnever-persist-me`\n"@\nGet-Date\npending`\n',
        encoding="utf-8-sig",
    )
    assert ingest_history(history, "powershell", db_path=database) == 3
    assert ingest_history(history, "powershell", db_path=database) == 0
    with history.open("a", encoding="utf-8") as stream:
        stream.write("finished\nGet-Location\n")
    assert ingest_history(history, "powershell", db_path=database) == 2
    with connect(database) as db:
        rows = db.execute(
            "SELECT command, exit_code, cwd FROM shell_events ORDER BY id"
        ).fetchall()
        assert [r["command"] for r in rows] == [
            "Get-Date",
            "[REDACTED]",
            "Get-Date",
            "pending\nfinished",
            "Get-Location",
        ]
        assert all(r["exit_code"] is None and r["cwd"] == "" for r in rows)
        assert "never-persist-me" not in "\n".join(db.iterdump())
    assert b"never-persist-me" not in database.read_bytes()
    history.write_text("Get-Location\n")
    assert ingest_history(history, "powershell", db_path=database) == 0


def test_history_default_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setattr(shell_collector.sys, "platform", "win32")
    assert (
        shell_collector.default_history_path("powershell")
        == tmp_path
        / "roaming/Microsoft/Windows/PowerShell/PSReadLine/ConsoleHost_history.txt"
    )
    monkeypatch.setattr(shell_collector.sys, "platform", "linux")
    assert (
        shell_collector.default_history_path("powershell")
        == tmp_path / "data/powershell/PSReadLine/ConsoleHost_history.txt"
    )


def test_powershell_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHRONOS_DB_PATH", str(tmp_path / "db"))
    history = tmp_path / "ConsoleHost_history.txt"
    history.write_text("Get-Date\n")
    result = CliRunner().invoke(
        app, ["ingest", "--shell", "powershell", "--history-file", str(history)]
    )
    assert result.exit_code == 0 and "1 new shell events" in result.output
    result = CliRunner().invoke(app, ["hook", "powershell"])
    assert result.exit_code == 0
    assert "function global:prompt" in result.output
    assert render_hook("pwsh") == render_hook("powershell")


@pytest.fixture
def pwsh() -> str:
    executable = os.environ.get("CHRONOS_TEST_PWSH") or shutil.which("pwsh")
    if not executable:
        pytest.skip("PowerShell unavailable; set CHRONOS_TEST_PWSH for live hook tests")
    return executable


def psquote(value: str | Path) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def run_script(
    pwsh: str, script: Path, cwd: Path, database: Path
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [pwsh, "-NoLogo", "-NoProfile", "-NonInteractive", "-File", str(script)],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=30,
        env={**os.environ, "CHRONOS_DB_PATH": str(database)},
    )


def test_live_prompt_capture(pwsh: str, tmp_path: Path) -> None:
    hook = tmp_path / "hook.ps1"
    hook.write_text(render_hook("powershell"))
    database = tmp_path / "events.db"
    script = tmp_path / "run.ps1"
    script.write_text(f"""
$ErrorActionPreference = 'Stop'
function global:prompt {{ 'custom> ' }}
. {psquote(hook)}
. {psquote(hook)}
if ($env:CHRONOS_SHELL_HOOK -ne 'powershell') {{ throw 'hook failed to install' }}
$global:LASTEXITCODE = 7
$commands = @('Write-Output hello', '$env:TOKEN = "never-persist-me"')
foreach ($command in $commands) {{
    $now = Get-Date
    Add-History -InputObject ([pscustomobject]@{{CommandLine=$command;
        ExecutionStatus='Completed'; StartExecutionTime=$now; EndExecutionTime=$now}})
    $output = prompt
    if ($output -ne 'custom> ') {{ throw 'prompt output changed' }}
    if ($global:LASTEXITCODE -ne 7) {{ throw 'exit code changed' }}
    $null = prompt
}}
Start-Sleep -Seconds 4
""")
    result = run_script(pwsh, script, tmp_path, database)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stderr == ""
    with connect(database) as db:
        rows = db.execute(
            "SELECT command, exit_code, cwd FROM shell_events ORDER BY id"
        ).fetchall()
        assert sorted(r["command"] for r in rows) == [
            "Write-Output hello",
            "[REDACTED]",
        ]
        assert all(r["exit_code"] == 0 and r["cwd"] == str(tmp_path) for r in rows)
        assert "never-persist-me" not in "\n".join(db.iterdump())
    assert b"never-persist-me" not in database.read_bytes()


def test_prompt_does_not_wait_for_worker(
    pwsh: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if os.name == "nt":
        pytest.skip("Slow worker fixture uses a POSIX executable")
    from chronos.core import powershell

    slow_worker = tmp_path / "slow-worker"
    slow_worker.write_text("#!/bin/sh\nsleep 2\n")
    slow_worker.chmod(0o700)
    monkeypatch.setattr(powershell.sys, "executable", str(slow_worker))
    hook = tmp_path / "hook.ps1"
    hook.write_text(render_hook("powershell"))
    script = tmp_path / "run.ps1"
    script.write_text(f"""
$ErrorActionPreference = 'Stop'
. {psquote(hook)}
if ($env:CHRONOS_SHELL_HOOK -ne 'powershell') {{ throw 'not installed' }}
$now = Get-Date
Add-History -InputObject ([pscustomobject]@{{CommandLine='echo hello';
    ExecutionStatus='Completed'; StartExecutionTime=$now; EndExecutionTime=$now}})
$watch = [Diagnostics.Stopwatch]::StartNew()
$null = prompt
$watch.Stop()
if ($watch.Elapsed.TotalSeconds -gt 1) {{ throw 'prompt blocked on worker' }}
Start-Sleep -Seconds 3
""")
    result = run_script(pwsh, script, tmp_path, tmp_path / "unused.db")
    assert result.returncode == 0, result.stdout + result.stderr


def test_prompt_redacts_before_transport(
    pwsh: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if os.name == "nt":
        pytest.skip("Transport observer fixture uses a POSIX executable")
    import sys

    from chronos.collectors.hook_collector import HookEvent
    from chronos.core import powershell

    capture = tmp_path / "transport.bin"
    recorder = tmp_path / "recorder with ' quote"
    recorder.write_text(
        f"#!{sys.executable}\n"
        "import os, pathlib, sys\n"
        "pathlib.Path(os.environ['CHRONOS_CAPTURE_PATH']).write_bytes("
        "sys.stdin.buffer.read())\n"
    )
    recorder.chmod(0o700)
    monkeypatch.setenv("CHRONOS_CAPTURE_PATH", str(capture))
    monkeypatch.setattr(powershell.sys, "executable", str(recorder))
    hook = tmp_path / "hook.ps1"
    hook.write_text(render_hook("powershell"))
    script = tmp_path / "run.ps1"
    script.write_text(f"""
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
function global:prompt {{ 'custom> ' }}
. {psquote(hook)}
if ($env:CHRONOS_SHELL_HOOK -ne 'powershell') {{ throw 'not installed' }}
Remove-Variable LASTEXITCODE -Scope Global -ErrorAction SilentlyContinue
$null = prompt
$now = Get-Date
Add-History -InputObject ([pscustomobject]@{{
    CommandLine='$env:API_KEY = "never-transport-me"';
    ExecutionStatus='Failed'; StartExecutionTime=$now; EndExecutionTime=$now}})
$null = prompt
Start-Sleep -Seconds 3
""")
    result = run_script(pwsh, script, tmp_path, tmp_path / "unused.db")
    assert result.returncode == 0, result.stdout + result.stderr
    assert capture.exists(), result.stderr
    event = HookEvent.from_payload(capture.read_bytes())
    assert event.command == "[REDACTED]"
    assert event.exit_code == 1
    assert b"never-transport-me" not in capture.read_bytes()

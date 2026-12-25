"""PowerShell prompt capture; bounded background stdin transport, no shell eval."""

from __future__ import annotations

import sys

from chronos.security.redactor import _SECRET, _VALUE

_TEMPLATE = r"""# Chronos PowerShell prompt hook (PowerShell 5.1+ / 7+).
if (-not (Get-Variable _ChronosInstalled -Scope Global -ErrorAction SilentlyContinue)) {
    try {
        if (-not ('ChronosPromptRecorder' -as [type])) {
            Add-Type -ErrorAction Stop -TypeDefinition @'
using System;
using System.Diagnostics;
using System.Text;
using System.Threading;
public static class ChronosPromptRecorder {
    private static int active;
    public static void Send(string executable, string payload) {
        if (payload.Length > 32768) return;
        if (Interlocked.Increment(ref active) > 4) {
            Interlocked.Decrement(ref active); return;
        }
        ThreadPool.QueueUserWorkItem(delegate {
            try {
                using (var process = new Process()) {
                    process.StartInfo = new ProcessStartInfo(executable,
                        "-m chronos.collectors.hook_collector") {
                        UseShellExecute = false, CreateNoWindow = true,
                        RedirectStandardInput = true, RedirectStandardOutput = true,
                        RedirectStandardError = true
                    };
                    process.Start();
                    try {
                        process.BeginOutputReadLine();
                        process.BeginErrorReadLine();
                        byte[] bytes = new UTF8Encoding(false).GetBytes(payload);
                        var input = process.StandardInput.BaseStream;
                        if (!input.WriteAsync(bytes, 0, bytes.Length).Wait(1000))
                            return;
                        input.Close();
                        process.WaitForExit(15000);
                    } finally {
                        if (!process.HasExited) process.Kill();
                    }
                }
            } catch { /* Best effort: never disrupt the interactive shell. */ }
            finally { Interlocked.Decrement(ref active); }
        });
    }
}
'@
        }
        $promptCommand = Get-Command prompt -ErrorAction Stop
        $global:_ChronosOriginalPrompt = $promptCommand.ScriptBlock
        $global:_ChronosSession = [Guid]::NewGuid().ToString()
        $global:_ChronosLastId = 0
        $last = Get-History -Count 1
        if ($last) { $global:_ChronosLastId = $last.Id }
        $global:_ChronosCwd = $PWD.ProviderPath
        $global:_ChronosInstalled = $true
        function global:prompt {
            # Capture status before any other command changes it.
            $previousOK = $?
            $previousExit = Get-Variable LASTEXITCODE -Scope Global `
                -ValueOnly -ErrorAction SilentlyContinue
            try {
                $entry = Get-History -Count 1
                if ($entry -and $entry.Id -ne $global:_ChronosLastId) {
                    $global:_ChronosLastId = $entry.Id
                    $command = $entry.CommandLine
                    $pattern = '__PATTERN__'
                    if ($command -match $pattern) { $command = '[REDACTED]' }
                    $code = 0
                    if (-not $previousOK -or $entry.ExecutionStatus -eq 'Failed') {
                        $code = 1
                    }
                    # Native LASTEXITCODE can be stale after PowerShell commands;
                    # report success/failure, never attribute a stale numeric code.
                    $epoch = [DateTime]::SpecifyKind([DateTime]'1970-01-01', 'Utc')
                    $startTime = $entry.StartExecutionTime.ToUniversalTime()
                    $start = ($startTime - $epoch).TotalSeconds
                    $endTime = $entry.EndExecutionTime.ToUniversalTime()
                    $end = ($endTime - $epoch).TotalSeconds
                    $culture = [Globalization.CultureInfo]::InvariantCulture
                    $cwd = $global:_ChronosCwd
                    if ($cwd -and $cwd -notmatch $pattern -and
                        $command.Length -le 16000 -and
                        $command.IndexOf([char]0) -lt 0) {
                        $fields = @("$global:_ChronosSession-$($entry.Id)",
                            $start.ToString('R', $culture),
                            $end.ToString('R', $culture),
                            $cwd, [string]$code, $command, '')
                        [ChronosPromptRecorder]::Send(
                            '__PYTHON__', ($fields -join "`0"))
                    }
                }
            } catch { } finally {
                $global:_ChronosCwd = $PWD.ProviderPath
                $global:LASTEXITCODE = $previousExit
            }
            & $global:_ChronosOriginalPrompt
        }
        $env:CHRONOS_SHELL_HOOK = 'powershell'
    } catch { }
}
"""


def render_powershell_hook() -> str:
    """Redact before transport as well as at the existing database boundary."""
    pattern = f"(?:{_SECRET.pattern})|(?:{_VALUE.pattern})"
    return _TEMPLATE.replace("__PATTERN__", pattern.replace("'", "''")).replace(
        "__PYTHON__", sys.executable.replace("'", "''")
    )

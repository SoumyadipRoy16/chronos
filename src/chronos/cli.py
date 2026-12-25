"""Chronos command-line entrypoint."""

from __future__ import annotations

import sqlite3
import subprocess
from pathlib import Path
from typing import cast

import typer
from rich.console import Console

from chronos.agent.archaeologist import AgentError
from chronos.agent.commands import ask_question
from chronos.collectors.shell_collector import (
    Shell,
    default_history_path,
    ingest_history,
)
from chronos.core.diff_view import render_diff
from chronos.core.differ import compare_timeline
from chronos.core.setup import initialize
from chronos.core.snapshot import take_snapshot
from chronos.security.redactor import redact_text

app = typer.Typer(help="Explore your local development timeline.", no_args_is_help=True)


@app.callback()
def main() -> None:
    """Local-first Git, shell, and environment archaeology."""


@app.command()
def init() -> None:
    """Create the local database and default configuration."""
    try:
        db_path, config_path = initialize()
    except (OSError, sqlite3.Error, ValueError) as exc:
        Console(stderr=True).print(f"Initialization failed: {exc}", markup=False)
        raise typer.Exit(code=1) from exc
    Console().print(
        f"Chronos initialized.\nDatabase: {db_path}\nConfig: {config_path}",
        markup=False,
    )


@app.command()
def ingest(
    shell: str = typer.Option("bash", help="History format: bash, zsh, or fish."),
    history_file: Path | None = typer.Option(None, help="Override the history file."),
) -> None:
    """Ingest unseen shell history records with conservative secret redaction."""
    if shell not in {"bash", "zsh", "fish"}:
        raise typer.BadParameter("Choose bash, zsh, or fish", param_hint="--shell")
    selected = cast(Shell, shell)
    try:
        with Console().status("Ingesting shell history..."):
            count = ingest_history(
                history_file or default_history_path(selected), selected
            )
    except (OSError, sqlite3.Error, ValueError, OverflowError) as exc:
        Console(stderr=True).print(
            f"Ingestion failed: {redact_text(str(exc))}", markup=False
        )
        raise typer.Exit(code=1) from exc
    Console().print(f"Ingested {count} new shell events.")


@app.command()
def snapshot(
    repo: Path = typer.Option(Path("."), help="Git repository to inspect."),
) -> None:
    """Capture Git, packages, runtime versions and listening ports."""
    try:
        with Console().status("Collecting snapshot..."):
            snapshot_id = take_snapshot(repo)
    except (OSError, sqlite3.Error, ValueError, subprocess.SubprocessError) as exc:
        Console(stderr=True).print(
            f"Snapshot failed: {redact_text(str(exc))}", markup=False
        )
        raise typer.Exit(code=1) from exc
    Console().print(f"Created snapshot {snapshot_id}.")


@app.command()
def diff(
    from_ref: str = typer.Option(
        ..., "--from", help="Snapshot ID, commit hash or time."
    ),
    to_ref: str = typer.Option("now", "--to", help="Snapshot ID, commit hash or time."),
    repo: Path | None = typer.Option(None, help="Select a recorded repository root."),
) -> None:
    """Compare code, shell activity and environment between recorded states."""
    try:
        result = compare_timeline(from_ref, to_ref, repo=repo)
    except (OSError, sqlite3.Error, ValueError, OverflowError) as exc:
        Console(stderr=True).print(
            f"Diff failed: {redact_text(str(exc))}", markup=False
        )
        raise typer.Exit(code=1) from exc
    render_diff(result, Console())


@app.command()
def ask(
    question: str = typer.Argument(
        ..., help="Question about your development timeline."
    ),
    repo: Path | None = typer.Option(None, help="Repository root to investigate."),
    model: str | None = typer.Option(
        None, help="Override the configured LiteLLM model."
    ),
    max_steps: int | None = typer.Option(None, min=1, max=20),
    allow_cloud_fallback: bool | None = typer.Option(
        None,
        "--allow-cloud-fallback/--no-allow-cloud-fallback",
        help="Allow redacted evidence to be sent to a cloud fallback.",
    ),
    execute_fix: bool = typer.Option(
        False, help="Offer to execute the suggested fix after confirmation."
    ),
) -> None:
    """Investigate a regression using read-only tools and a local model by default."""
    try:
        code = ask_question(
            question,
            repo=repo,
            model=model,
            max_steps=max_steps,
            allow_cloud_fallback=allow_cloud_fallback,
            execute_fix=execute_fix,
        )
    except (AgentError, OSError, sqlite3.Error, ValueError) as exc:
        Console(stderr=True).print(
            f"Investigation failed: "
            f"{str(exc) if isinstance(exc, AgentError) else redact_text(str(exc))}",
            markup=False,
        )
        raise typer.Exit(code=1) from exc
    if code:
        raise typer.Exit(code=code)


@app.command()
def hook(
    shell: str = typer.Argument(..., help="Shell to integrate: bash, zsh, or fish."),
) -> None:
    """Print a hook for eval/source; startup files are never modified automatically."""
    from chronos.core.hooks import render_hook

    try:
        script = render_hook(shell)
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="shell") from exc
    typer.echo(script, nl=False)


@app.command()
def tui(
    repo: Path | None = typer.Option(None, help="Filter to a repository root."),
) -> None:
    """Browse snapshots, commits and failed commands in an interactive timeline."""
    from chronos.tui.app import ChronosApp

    ChronosApp(repo=repo).run()


_git_hook_app = typer.Typer(
    help="Manage opt-in background Git snapshots.", no_args_is_help=True
)
app.add_typer(_git_hook_app, name="git-hook")


def _manage_git_hooks(repo: Path, *, install: bool) -> None:
    from chronos.core.git_hooks import manage_hooks

    try:
        changed = manage_hooks(repo, install=install)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        Console(stderr=True).print(
            f"Git hook update failed: {redact_text(str(exc))}", markup=False
        )
        raise typer.Exit(code=1) from exc
    action = "Installed" if install else "Uninstalled"
    Console().print(f"{action} Chronos blocks in {len(changed)} Git hooks.")
    if install:
        Console().print(
            "User hook logic is preserved. Earlier exit/exec skips appended blocks."
        )


@_git_hook_app.command("install")
def git_hook_install(
    repo: Path = typer.Option(Path("."), help="Git working tree to integrate."),
) -> None:
    """Append background snapshot blocks without replacing existing user hooks."""
    _manage_git_hooks(repo, install=True)


@_git_hook_app.command("uninstall")
def git_hook_uninstall(
    repo: Path = typer.Option(Path("."), help="Git working tree to update."),
) -> None:
    """Remove only Chronos-managed blocks, preserving user hook content."""
    _manage_git_hooks(repo, install=False)


@app.command()
def doctor(
    repo: Path = typer.Option(Path("."), help="Git working tree to inspect."),
    timeout: float = typer.Option(
        2, min=0.1, max=10, help="DB/HTTP timeout in seconds."
    ),
) -> None:
    """Check local storage, hooks and Ollama without repairing or changing anything."""
    from chronos.core.doctor import diagnose, render_checks

    checks = diagnose(repo, timeout=timeout)
    render_checks(checks, Console())
    if any(check.status == "FAIL" for check in checks):
        raise typer.Exit(code=1)


@app.command()
def bisect(
    good: str = typer.Option(..., help="Known-good ancestor commit."),
    bad: str = typer.Option(..., help="Known-bad descendant commit."),
    cmd: str = typer.Option(
        ..., help="One executable invocation, without shell expansion."
    ),
    repo: Path = typer.Option(Path("."), help="Repository to investigate."),
    timeout: float = typer.Option(
        60, min=0.05, max=3600, help="Per-test timeout in seconds."
    ),
) -> None:
    """Find a first bad commit in a temporary worktree after explicit confirmation."""
    from chronos.core.bisector import BisectError, execute, prepare

    console = Console()
    try:
        plan = prepare(repo, good, bad, cmd, timeout)
        console.print(
            f"Test: {redact_text(cmd)}\n"
            f"Range: {plan.good} → {plan.bad}\n"
            "Tests run in a disposable worktree, not a sandbox. "
            "The command can still access files outside it.",
            markup=False,
        )
        if not typer.confirm(
            "Run this test command on multiple commits?", default=False
        ):
            console.print("Bisection cancelled; no worktree or test process created.")
            return
        result = execute(plan)
    except (BisectError, OSError) as exc:
        Console(stderr=True).print(
            f"Bisection failed: {redact_text(str(exc))}", markup=False
        )
        raise typer.Exit(code=1) from exc
    console.print(
        f"First bad commit: {result.first_bad}\n{result.message}", markup=False
    )
    for trial in result.trials:
        console.print(f"{trial.commit[:12]}: exit {trial.exit_code}", markup=False)
        if trial.output:
            console.print(trial.output, markup=False)
    console.print(result.note, markup=False)
    if result.drift:
        for changes in (
            result.drift.packages,
            result.drift.versions,
            result.drift.lockfiles,
            result.drift.containers,
        ):
            for change in changes:
                console.print(
                    f"{change.name}: {change.before} → {change.after}", markup=False
                )


@app.command("export")
def export_command(
    from_ref: str = typer.Option(
        ..., "--from", help="Starting snapshot, commit, or time."
    ),
    to_ref: str = typer.Option("now", "--to", help="Ending snapshot, commit, or time."),
    repo: Path | None = typer.Option(None, help="Select a recorded repository."),
    format: str = typer.Option("markdown", help="markdown or json."),
    output: Path | None = typer.Option(
        None, help="Create a new output file instead of stdout."
    ),
) -> None:
    """Export a redacted incident summary; nothing is posted to GitHub."""
    from chronos.core.exporter import export_incident, write_export

    if format not in {"markdown", "json"}:
        raise typer.BadParameter("Choose markdown or json", param_hint="--format")
    try:
        content = export_incident(from_ref, to_ref, repo=repo, format=format)
        if output is None:
            typer.echo(content, nl=False)
        else:
            write_export(output, content)
            Console(stderr=True).print("Incident summary written.")
    except (OSError, ValueError, sqlite3.Error) as exc:
        Console(stderr=True).print(
            f"Export failed: {redact_text(str(exc))}", markup=False
        )
        raise typer.Exit(code=1) from exc


@app.command()
def prune(
    older_than: float = typer.Option(
        ..., min=0, help="Remove evidence older than this many days."
    ),
    keep_snapshots: int = typer.Option(
        1, min=0, help="Keep newest N snapshots per repository, plus pins."
    ),
    vacuum: bool = typer.Option(
        False, help="Reclaim SQLite disk space after committing pruning."
    ),
) -> None:
    """Permanently remove old evidence and prevent it from being re-imported."""
    from chronos.storage.db import prune_database

    try:
        result = prune_database(
            older_than, keep_snapshots=keep_snapshots, vacuum=vacuum
        )
    except (OSError, sqlite3.Error, ValueError) as exc:
        Console(stderr=True).print(
            f"Prune failed: {redact_text(str(exc))}", markup=False
        )
        raise typer.Exit(code=1) from exc
    Console().print(
        f"Removed {result.shell_events} shell events, {result.snapshots} snapshots, "
        f"{result.git_commits} commit records, "
        f"{result.history_markers + result.hook_markers} deduplication markers, "
        f"and {result.fts_entries} FTS entries.\nCutoff: {result.cutoff}",
        markup=False,
    )
    if result.invalid_timestamps:
        Console().print(
            f"Retained {result.invalid_timestamps} records with invalid timestamps."
        )
    if result.vacuumed:
        Console().print("VACUUM completed.")
    if result.warning:
        Console(stderr=True).print(result.warning)
        raise typer.Exit(code=1)

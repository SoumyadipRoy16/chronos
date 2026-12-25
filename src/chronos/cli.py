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
from chronos.core.branding import render_banner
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
def repos() -> None:
    """List recorded repositories and evidence counts without changing the database."""
    from rich.table import Table
    from rich.text import Text

    from chronos.storage.db import list_repositories

    try:
        repositories = list_repositories()
    except (OSError, ValueError, sqlite3.Error):
        Console(stderr=True).print(
            "Cannot read repositories. Check the database or run chronos init."
        )
        raise typer.Exit(code=1) from None
    console = Console()
    if not repositories:
        console.print("No tracked repositories. Run chronos snapshot --repo <path>.")
        return
    table = Table(title="Tracked repositories", expand=True)
    for name in (
        "Repository",
        "Disk",
        "Snapshots",
        "Pins",
        "Latest snapshot",
        "Shell events",
    ):
        table.add_column(name)
    for repo in repositories:
        table.add_row(
            Text(repo.repo_path),
            repo.disk_status,
            str(repo.snapshots),
            str(repo.pins),
            Text(repo.latest_snapshot),
            str(repo.shell_events),
        )
    console.print(table)


@app.command()
def mcp(
    repo: Path | None = typer.Option(None, help="Repository scope (default: cwd)."),
) -> None:
    """Serve read-only investigation tools over MCP JSON-RPC stdio."""
    from chronos.mcp.server import serve

    try:
        serve(repo)
    except (OSError, ValueError):
        Console(stderr=True).print("MCP server could not start.")
        raise typer.Exit(code=1) from None
    except (KeyboardInterrupt, EOFError):
        return


@app.command()
def init() -> None:
    """Create the local database and default configuration."""
    try:
        db_path, config_path = initialize()
    except (OSError, sqlite3.Error, ValueError) as exc:
        Console(stderr=True).print(f"Initialization failed: {exc}", markup=False)
        raise typer.Exit(code=1) from exc
    console = Console()
    render_banner(console)
    console.print(
        f"Chronos initialized.\nDatabase: {db_path}\nConfig: {config_path}",
        markup=False,
    )


@app.command()
def setup(
    repo: Path | None = typer.Option(
        None, help="Also offer Git hooks for this repository."
    ),
    dry_run: bool = typer.Option(
        False, help="Preview without creating or changing files."
    ),
    yes: bool = typer.Option(
        False, "--yes", help="Approve profile setup and requested Git hooks."
    ),
    shell: str | None = typer.Option(None, help="Override detected shell."),
    profile: Path | None = typer.Option(
        None, help="Override startup file (e.g. a host-specific $PROFILE)."
    ),
) -> None:
    """Preview and install shell integration with backups and a health check."""
    from chronos.core.setup_wizard import run_setup

    try:
        healthy = run_setup(
            repo=repo, dry_run=dry_run, yes=yes, shell=shell, profile=profile
        )
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError) as exc:
        Console(stderr=True).print(
            f"Setup failed: {redact_text(str(exc))}", markup=False
        )
        raise typer.Exit(code=1) from exc
    if not healthy:
        raise typer.Exit(code=1)


@app.command()
def ingest(
    shell: str = typer.Option(
        "bash", help="History format: bash, zsh, fish, or powershell."
    ),
    history_file: Path | None = typer.Option(None, help="Override the history file."),
) -> None:
    """Ingest unseen shell history records with conservative secret redaction."""
    if shell not in {"bash", "zsh", "fish", "powershell"}:
        raise typer.BadParameter(
            "Choose bash, zsh, fish, or powershell", param_hint="--shell"
        )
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
def watch(
    repo: Path = typer.Option(Path("."), help="Git working tree to watch."),
    interval: float = typer.Option(
        30, min=5, help="Seconds between checks (minimum 5)."
    ),
    max_snapshots: int = typer.Option(
        100, min=1, help="Maximum new snapshots this session."
    ),
) -> None:
    """Record snapshots only when Git or tracked root manifests change; Ctrl-C stops."""
    from chronos.core.watcher import watch as watch_repository

    console = Console()
    try:
        count = watch_repository(
            repo,
            interval=interval,
            max_snapshots=max_snapshots,
            on_ready=lambda: console.print(
                "Baseline observed; waiting for drift. Ctrl-C to stop."
            ),
            on_snapshot=lambda snapshot_id: console.print(
                f"Recorded snapshot {snapshot_id}."
            ),
        )
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError) as exc:
        Console(stderr=True).print(
            f"Watch failed: {redact_text(str(exc))}", markup=False
        )
        raise typer.Exit(code=1) from exc
    console.print(f"Watch stopped: {count} snapshots recorded.")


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
        ..., "--from", help="Snapshot ID, pin:<label>, commit hash or time."
    ),
    to_ref: str = typer.Option(
        "now", "--to", help="Snapshot ID, pin:<label>, commit hash or time."
    ),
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


_service_app = typer.Typer(help="Manage a user-level background watcher.")
app.add_typer(_service_app, name="service")


def _manage_service(repo: Path, interval: int, dry_run: bool, action: str) -> None:
    from chronos.core.service import manage_service, plan_service

    try:
        result = manage_service(plan_service(repo, interval), action, dry_run=dry_run)
    except (OSError, ValueError, subprocess.SubprocessError):
        Console(stderr=True).print(
            "Service operation failed. Check paths, managed files "
            "and user service manager."
        )
        raise typer.Exit(code=1) from None
    Console().print(result, markup=False, highlight=False, soft_wrap=True)


@_service_app.command("install")
def service_install(
    repo: Path = typer.Option(Path(".")),
    interval: int = typer.Option(30, min=5, max=86400),
    dry_run: bool = typer.Option(False),
) -> None:
    """Install and activate a watcher (Windows: configure next sign-in)."""
    _manage_service(repo, interval, dry_run, "install")


@_service_app.command("uninstall")
def service_uninstall(
    repo: Path = typer.Option(Path(".")),
    interval: int = typer.Option(30, min=5, max=86400),
    dry_run: bool = typer.Option(False),
) -> None:
    """Remove only Chronos-managed watcher service files."""
    _manage_service(repo, interval, dry_run, "uninstall")


@_service_app.command("status")
def service_status(
    repo: Path = typer.Option(Path(".")),
    interval: int = typer.Option(30, min=5, max=86400),
    dry_run: bool = typer.Option(False),
) -> None:
    """Inspect watcher status without changing files or service state."""
    _manage_service(repo, interval, dry_run, "status")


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
        ..., "--from", help="Starting snapshot, pin:<label>, commit, or time."
    ),
    to_ref: str = typer.Option(
        "now", "--to", help="Ending snapshot, pin:<label>, commit, or time."
    ),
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


@app.command()
def pin(
    snapshot_id: int = typer.Argument(..., min=1),
    label: str | None = typer.Option(None, help="Unique label within this repository."),
    note: str | None = typer.Option(
        None, help="Pin note; secrets are redacted before storage."
    ),
    repo: Path | None = typer.Option(
        None, help="Restrict to this recorded repository root."
    ),
) -> None:
    """Protect a snapshot from pruning, optionally giving it a label and note."""
    from chronos.storage.db import pin_snapshot

    try:
        pin_snapshot(snapshot_id, label=label, note=note, repo=repo)
    except (OSError, sqlite3.Error, ValueError) as exc:
        Console(stderr=True).print(f"Pin failed: {redact_text(str(exc))}", markup=False)
        raise typer.Exit(code=1) from exc
    Console().print(f"Pinned snapshot #{snapshot_id}.", markup=False)


@app.command()
def unpin(
    snapshot_id_or_label: str = typer.Argument(...),
    repo: Path | None = typer.Option(
        None, help="Restrict to this recorded repository root."
    ),
) -> None:
    """Remove a pin by snapshot ID or label, preserving the snapshot itself."""
    from chronos.storage.db import unpin_snapshot

    try:
        identifier = unpin_snapshot(snapshot_id_or_label, repo=repo)
    except (OSError, sqlite3.Error, ValueError) as exc:
        Console(stderr=True).print(
            f"Unpin failed: {redact_text(str(exc))}", markup=False
        )
        raise typer.Exit(code=1) from exc
    Console().print(
        f"Unpinned snapshot #{identifier}; snapshot retained.", markup=False
    )


@app.command()
def pins(
    repo: Path | None = typer.Option(
        None, help="Restrict to this recorded repository root."
    ),
) -> None:
    """List pinned snapshots and their labels, dates, commits, and redacted notes."""
    from rich.table import Table
    from rich.text import Text

    from chronos.storage.db import list_pins

    try:
        rows = list_pins(repo=repo)
    except (OSError, sqlite3.Error, ValueError) as exc:
        Console(stderr=True).print(
            f"Pins failed: {redact_text(str(exc))}", markup=False
        )
        raise typer.Exit(code=1) from exc
    if not rows:
        Console().print("No pinned snapshots.")
        return
    table = Table(title="Pinned snapshots")
    for column in ("Snapshot", "Label", "Timestamp", "Commit", "Repository", "Note"):
        table.add_column(column)
    for row in rows:
        table.add_row(
            *(
                Text(redact_text(str(row[key] or "—")))
                for key in (
                    "snapshot_id",
                    "label",
                    "timestamp",
                    "git_commit",
                    "repo_path",
                    "note",
                )
            )
        )
    Console().print(table)

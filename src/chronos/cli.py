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
    shell: str = typer.Argument(..., help="Shell to integrate: bash or zsh."),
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

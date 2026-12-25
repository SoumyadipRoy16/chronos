"""Rich presentation of a structured timeline comparison."""

from __future__ import annotations

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from chronos.core.differ import TimelineDiff


def render_diff(result: TimelineDiff, console: Console) -> None:
    endpoints = Table(title="Timeline comparison", expand=True)
    endpoints.add_column("Evidence")
    endpoints.add_column("From", ratio=1)
    endpoints.add_column("To", ratio=1)
    for label, before, after in [
        (
            "Window (UTC)",
            result.window_start.isoformat(),
            result.window_end.isoformat(),
        ),
        ("Snapshot", str(result.start.id), str(result.end.id)),
        (
            "Recorded at",
            result.start.timestamp.isoformat(),
            result.end.timestamp.isoformat(),
        ),
        (
            "Commit",
            result.start.git_commit or "No commit",
            result.end.git_commit or "No commit",
        ),
        (
            "Branch",
            result.start.git_branch or "Detached / unknown",
            result.end.git_branch or "Detached / unknown",
        ),
    ]:
        endpoints.add_row(Text(label), Text(before), Text(after))
    console.print(endpoints)
    console.print(
        Panel(
            Text(
                result.code.stat
                or (
                    "No committed code changes."
                    if result.code.available
                    else result.code.note or "Unavailable"
                ),
            ),
            title="Code changes",
        )
    )
    if result.code.commits:
        commits = Table(title="Commits reachable from To but not From", expand=True)
        commits.add_column("Commit")
        commits.add_column("Message", ratio=1)
        for commit in result.code.commits:
            commits.add_row(Text(commit.sha[:12]), Text(commit.message))
        console.print(commits)
    drift = Table(title="Environment drift", expand=True)
    drift.add_column("Item", ratio=2)
    drift.add_column("From", ratio=1)
    drift.add_column("To", ratio=1)
    for change in result.environment.packages:
        drift.add_row(
            Text(f"{change.manager}/{change.name} ({change.kind})"),
            Text(change.before if change.before is not None else "Absent"),
            Text(change.after if change.after is not None else "Absent"),
        )
    for version in result.environment.versions:
        drift.add_row(
            Text(f"Runtime: {version.name}"),
            Text(version.before or "Unknown"),
            Text(version.after or "Unknown"),
        )
    for label, changes in (
        ("SHA-256", result.environment.lockfiles),
        ("Docker image", result.environment.containers),
    ):
        for change in changes:
            drift.add_row(
                Text(f"{label}: {change.name} ({change.kind})"),
                Text(change.before if change.before is not None else "Absent"),
                Text(change.after if change.after is not None else "Absent"),
            )
    for key in result.environment.env_keys_added:
        drift.add_row(Text(f"Env key: {key}"), "Absent", "Present")
    for key in result.environment.env_keys_removed:
        drift.add_row(Text(f"Env key: {key}"), "Present", "Absent")
    if not drift.row_count:
        drift.add_row("No detected changes in comparable data", "—", "—")
    console.print(drift)
    shell = Table(title="Shell commands (start excluded, end included)", expand=True)
    shell.add_column("Time (UTC)")
    shell.add_column("Command", ratio=2)
    shell.add_column("Cwd", ratio=1)
    shell.add_column("Exit")
    for event in result.shell_commands:
        status = "Unknown" if event.exit_code is None else f"{event.exit_code}"
        if event.failed:
            status = f"FAILED ({event.exit_code})"
        shell.add_row(
            Text(event.timestamp.isoformat()),
            Text(event.command),
            Text(event.cwd or "Unknown"),
            Text(status),
            style="bold red" if event.failed else None,
        )
    if not result.shell_commands:
        shell.add_row("—", "No recorded commands in this window", "—", "—")
    console.print(shell)
    notes = [*result.notes, *result.environment.notes]
    if result.environment.unavailable_managers:
        notes.append(
            "Package comparison unavailable: "
            + ", ".join(result.environment.unavailable_managers)
        )
    for note in notes:
        console.print(Text(note, style="dim"))

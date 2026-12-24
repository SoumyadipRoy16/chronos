"""Report presentation and the explicit execution-confirmation boundary."""

from __future__ import annotations

import re
import shlex
import subprocess
import unicodedata
from pathlib import Path

import typer
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.text import Text

from chronos.agent.archaeologist import InvestigationReport, investigate
from chronos.agent.config import load_settings
from chronos.agent.tools import InvestigationTools
from chronos.security.redactor import REDACTED, redact_text


def _markdown_text(value: str) -> str:
    # Keep model evidence literal inside the Markdown layout (no links or markup).
    value = "".join(char for char in value if char == "\n" or ord(char) >= 32)
    return re.sub(r"([\\`*_{}\[\]()<>#+.!|~-])", r"\\\1", value)


def render_report(report: InvestigationReport, console: Console) -> None:
    lines = [
        "## Root cause",
        _markdown_text(report.root_cause),
        "",
        f"**Confidence:** {report.confidence_score:.0%}",
        "",
        "## Evidence timeline",
    ]
    for item in report.evidence_timeline:
        time = f"{item.timestamp}: " if item.timestamp else ""
        lines.append(
            f"- {_markdown_text(time + item.description)} "
            f"(call: {_markdown_text(item.tool_call_id)})"
        )
    if not report.evidence_timeline:
        lines.append("No supporting evidence was found.")
    console.print(Markdown("\n\n".join(lines)))
    console.print(
        Panel(
            Text(report.suggested_fix_command or "No fix suggested."),
            title="Suggested fix (not executed)",
        )
    )


def fix_arguments(command: str) -> list[str]:
    """Support one explicit executable invocation, without shell interpretation."""
    if not command.strip() or REDACTED in command or redact_text(command) != command:
        raise ValueError("A redacted or empty fix cannot be executed")
    if any(unicodedata.category(char).startswith("C") for char in command):
        raise ValueError("Control characters are not supported in fixes")
    if any(char in command for char in "|;&<>$`"):
        raise ValueError(
            "Shell operators and expansion are not supported; "
            "run the reviewed fix manually"
        )
    args = shlex.split(command)
    if not args or "=" in args[0] or args[0].startswith("-"):
        raise ValueError("The fix must start with an executable name")
    return args


def confirm_and_execute(command: str, repo: Path | None, console: Console) -> int:
    args = fix_arguments(command)
    if repo is None or not repo.is_dir():
        raise ValueError(
            "A valid repository directory is required to execute a fix; use --repo"
        )
    console.print(Text(f"Working directory: {repo}\nCommand: {shlex.join(args)}"))
    if not typer.confirm(
        "Execute this command? It may modify files or repository state.", default=False
    ):
        console.print("Fix not executed.")
        return 0
    try:
        completed = subprocess.run(
            args, cwd=repo, shell=False, check=False, timeout=300
        )
    except subprocess.TimeoutExpired:
        raise ValueError(
            "Fix exceeded the 300-second timeout; inspect its effects before retrying"
        ) from None
    return completed.returncode if completed.returncode >= 0 else 1


def ask_question(
    question: str,
    *,
    repo: Path | None = None,
    model: str | None = None,
    max_steps: int | None = None,
    allow_cloud_fallback: bool | None = None,
    execute_fix: bool = False,
) -> int:
    console = Console()
    settings = load_settings(
        model=model, max_steps=max_steps, allow_cloud_fallback=allow_cloud_fallback
    )
    tools = InvestigationTools(repo=repo)
    report = investigate(
        question,
        tools=tools,
        settings=settings,
        on_model=lambda selected: console.print(
            Text(f"Investigating with {redact_text(selected)}")
        ),
    )
    render_report(report, console)
    if execute_fix and report.suggested_fix_command:
        return confirm_and_execute(report.suggested_fix_command, tools.repo, console)
    return 0

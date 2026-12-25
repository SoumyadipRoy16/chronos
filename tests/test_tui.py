from __future__ import annotations

import asyncio
import hashlib
import json
import subprocess
import threading
from pathlib import Path
from typing import Any

import pytest
from textual.widgets import Input, ListView, RichLog, Static, TabbedContent
from typer.testing import CliRunner

from chronos.agent.archaeologist import AgentError, InvestigationReport
from chronos.cli import app as cli
from chronos.storage.db import connect, initialize_database
from chronos.tui import app as tui_module
from chronos.tui.app import ChronosApp
from chronos.tui.timeline import (
    inspect_entry,
    load_timeline,
)


@pytest.fixture
def timeline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    monkeypatch.setenv("HOME", str(tmp_path))
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args: str) -> str:
        return subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.com",
                "-c",
                "commit.gpgsign=false",
                *args,
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    git("init")
    database = initialize_database(tmp_path / "db")
    for index in (1, 2):
        (repo / "code.py").write_text(f"print({index})\n")
        git("add", "code.py")
        git("commit", "-m", f"Revision {index}")
        sha = git("rev-parse", "HEAD")
        with connect(database) as db:
            db.execute(
                "INSERT INTO snapshots(id,timestamp,repo_path,git_commit,"
                "env_fingerprint_json) VALUES (?,?,?,?,?)",
                (
                    index,
                    f"2026-12-2{index}T10:00:00Z",
                    str(repo),
                    sha,
                    json.dumps(
                        {
                            "package_managers": ["pip"],
                            "versions": {"python": "3.13"},
                            "env_keys": ["PATH"],
                        }
                    ),
                ),
            )
            db.execute(
                "INSERT INTO package_states VALUES (?,?,?,?)",
                (index, "pip", "pytest", str(index)),
            )
            db.execute(
                "INSERT INTO git_commits(snapshot_id,sha,message) VALUES (?,?,?)",
                (index, sha, f"Revision {index}"),
            )
    with connect(database) as db:
        db.execute(
            "INSERT INTO shell_events(timestamp,cwd,command,exit_code) "
            "VALUES (?,?,?,?)",
            ("2026-12-21T11:00:00Z", str(repo), "pytest [literal]", 1),
        )
        db.execute(
            "INSERT INTO shell_events(timestamp,cwd,command,exit_code) "
            "VALUES (?,?,?,?)",
            ("2026-12-21T12:00:00Z", "", "TOKEN=do-not-display", 2),
        )
    return database, repo


async def settle(app: ChronosApp, pilot: Any) -> None:
    for _ in range(3):
        await pilot.pause()
        await app.workers.wait_for_complete()


def text(app: ChronosApp, selector: str) -> str:
    return str(app.query_one(selector, Static).render())


def test_timeline_mount_navigation_and_tabs(timeline: tuple[Path, Path]) -> None:
    database, repo = timeline

    async def scenario() -> None:
        app = ChronosApp(db_path=database, repo=repo)
        async with app.run_test(size=(120, 35)) as pilot:
            await settle(app, pilot)
            assert {entry.kind for entry in app.entries} == {
                "snapshot",
                "commit",
                "failure",
            }
            assert app.selected is not None
            assert "Revision 2" in text(app, "#diff-content")
            assert app.query_one("#inspector", TabbedContent).active == "diffs"
            app.query_one("#timeline", ListView).focus()
            await pilot.press("home")
            await settle(app, pilot)
            assert app.selected and app.selected.key == "snapshot:1"
            assert "First recorded snapshot" in text(app, "#diff-content")
            await pilot.press("down")
            await settle(app, pilot)
            assert app.selected and app.selected.kind == "commit"
            assert "Revision 1" in text(app, "#diff-content")
            index = next(
                i for i, entry in enumerate(app.entries) if entry.key == "snapshot:2"
            )
            app.query_one("#timeline", ListView).index = index
            await settle(app, pilot)
            assert "code.py" in text(app, "#diff-content")
            await pilot.click("#--content-tab-env")
            assert app.query_one("#inspector", TabbedContent).active == "env"
            assert "1 → 2" in text(app, "#env-content")

    asyncio.run(scenario())


def test_missing_database_and_refresh(tmp_path: Path) -> None:
    database = tmp_path / "missing"

    async def scenario() -> None:
        app = ChronosApp(db_path=database)
        async with app.run_test(size=(100, 30)) as pilot:
            await settle(app, pilot)
            assert "No database" in text(app, "#note")
            assert not database.exists()
            initialize_database(database)
            with connect(database) as db:
                db.execute(
                    "INSERT INTO snapshots(timestamp,repo_path) VALUES (?,?)",
                    ("2026-12-21T10:00:00Z", str(tmp_path)),
                )
            await pilot.press("r")
            await settle(app, pilot)
            assert len(app.entries) == 1
            assert app.selected and app.selected.key == "snapshot:1"
            assert "First recorded snapshot" in text(app, "#diff-content")

    asyncio.run(scenario())


def test_failed_commands_redaction_and_read_only(timeline: tuple[Path, Path]) -> None:
    database, repo = timeline
    before = hashlib.sha256(database.read_bytes()).hexdigest()
    data = load_timeline(database, repo)
    assert data.entries == sorted(
        data.entries,
        key=lambda entry: (
            entry.timestamp,
            {"snapshot": 0, "commit": 1, "failure": 2}[entry.kind],
            entry.key,
        ),
    )
    failure = next(entry for entry in data.entries if entry.key == "failure:1")
    diff, _ = inspect_entry(database, failure)
    assert "pytest [literal]" in diff
    assert "Exit: 1" in diff
    assert "do-not-display" not in str(data)
    unscoped = next(entry for entry in data.entries if entry.key == "failure:2")
    assert unscoped.snapshot_id is None
    assert "unavailable" in inspect_entry(database, unscoped)[1].lower()
    assert hashlib.sha256(database.read_bytes()).hexdigest() == before


def test_ask_ai_worker_and_ui_remains_responsive(
    timeline: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    database, repo = timeline
    started, release = threading.Event(), threading.Event()
    questions: list[str] = []

    def fake_investigate(question: str, **kwargs: Any) -> InvestigationReport:
        questions.append(question)
        kwargs["on_model"]("ollama/llama3.2")
        started.set()
        assert release.wait(5)
        return InvestigationReport(
            root_cause="Insufficient evidence",
            evidence_timeline=[],
            confidence_score=0,
        )

    monkeypatch.setattr(tui_module, "investigate", fake_investigate)

    async def scenario() -> None:
        app = ChronosApp(db_path=database, repo=repo)
        async with app.run_test(size=(120, 35)) as pilot:
            await settle(app, pilot)
            await pilot.press("a")
            assert app.query_one("#inspector", TabbedContent).active == "ai"
            app.query_one("#question", Input).value = "Why did pytest fail?"
            await pilot.press("enter")
            assert await asyncio.to_thread(started.wait, 3)
            assert app.asking
            assert "ollama/llama3.2" in text(app, "#ai-status")
            app.query_one("#timeline", ListView).focus()
            await pilot.press("home")
            await pilot.pause()
            assert app.selected and app.selected.key == "snapshot:1"
            release.set()
            await settle(app, pilot)
            assert not app.asking
            assert "not executed" in text(app, "#ai-status")
            assert app.query_one("#chat-log", RichLog).lines
            assert "snapshot 2" in questions[0]
            assert not app.query_one("#question", Input).disabled

    try:
        asyncio.run(scenario())
    finally:
        release.set()


def test_agent_error_recovers_input(
    timeline: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    database, repo = timeline

    def fail(question: str, **kwargs: Any) -> InvestigationReport:
        raise AgentError("Model unavailable")

    monkeypatch.setattr(tui_module, "investigate", fail)

    async def scenario() -> None:
        app = ChronosApp(db_path=database, repo=repo)
        async with app.run_test(size=(100, 30)) as pilot:
            await settle(app, pilot)
            await pilot.press("a")
            app.query_one("#question", Input).value = "Why?"
            await pilot.click("#ask")
            await settle(app, pilot)
            assert not app.asking
            assert not app.query_one("#question", Input).disabled
            rendered = "\n".join(
                line.text for line in app.query_one("#chat-log", RichLog).lines
            )
            assert "Model unavailable" in rendered

    asyncio.run(scenario())


def test_cli_tui_wiring(
    timeline: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, repo = timeline
    launched: list[Path | None] = []
    monkeypatch.setattr(ChronosApp, "run", lambda self: launched.append(self.repo))
    result = CliRunner().invoke(cli, ["tui", "--repo", str(repo)])
    assert result.exit_code == 0, result.output
    assert launched == [repo]


def test_slow_inspection_cannot_replace_newer_selection(
    timeline: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    database, repo = timeline
    started, release = threading.Event(), threading.Event()
    original = tui_module.inspect_entry

    def inspect(database: Path, entry: Any) -> tuple[str, str]:
        if entry.key == "snapshot:1":
            started.set()
            release.wait(5)
            return "STALE RESULT", "STALE ENVIRONMENT"
        return original(database, entry)

    monkeypatch.setattr(tui_module, "inspect_entry", inspect)

    async def scenario() -> None:
        app = ChronosApp(db_path=database, repo=repo)
        async with app.run_test(size=(100, 30)) as pilot:
            await settle(app, pilot)
            await pilot.press("home")
            assert await asyncio.to_thread(started.wait, 3)
            await pilot.press("end")
            release.set()
            await settle(app, pilot)
            assert app.selected and app.selected.key == "commit:2"
            assert "Revision 2" in text(app, "#diff-content")
            assert "STALE" not in text(app, "#diff-content")

    try:
        asyncio.run(scenario())
    finally:
        release.set()


def test_corrupt_database_shows_recoverable_error(tmp_path: Path) -> None:
    database = tmp_path / "bad.db"
    database.write_bytes(b"not a database")

    async def scenario() -> None:
        app = ChronosApp(db_path=database)
        async with app.run_test(size=(80, 24)) as pilot:
            await settle(app, pilot)
            assert "Unable to read" in text(app, "#note")
            assert not app.entries
            await pilot.press("r")
            await settle(app, pilot)
            assert "Unable to read" in text(app, "#note")

    asyncio.run(scenario())


def test_env_drift_tab_shows_lockfiles_and_containers(
    timeline: tuple[Path, Path],
) -> None:
    database, repo = timeline
    with connect(database) as db:
        for index in (1, 2):
            row = db.execute(
                "SELECT env_fingerprint_json FROM snapshots WHERE id=?", (index,)
            ).fetchone()
            fingerprint = json.loads(row[0])
            fingerprint["lockfiles"] = {"uv.lock": str(index) * 64}
            fingerprint["containers"] = {"web": f"nginx:{index}"}
            db.execute(
                "UPDATE snapshots SET env_fingerprint_json=? WHERE id=?",
                (json.dumps(fingerprint), index),
            )

    async def scenario() -> None:
        app = ChronosApp(db_path=database, repo=repo)
        async with app.run_test(size=(140, 40)) as pilot:
            await settle(app, pilot)
            await pilot.click("#--content-tab-env")
            assert app.query_one("#inspector", TabbedContent).active == "env"
            rendered = text(app, "#env-content")
            assert "SHA-256: uv.lock" in rendered
            assert "1" * 64 in rendered and "2" * 64 in rendered
            assert "Docker image: web: nginx:1 → nginx:2 (changed)" in rendered
            app.query_one("#timeline", ListView).focus()
            await pilot.press("home")
            await settle(app, pilot)
            assert "web: nginx:1" in text(app, "#env-content")
            assert "nginx:2" not in text(app, "#env-content")

    asyncio.run(scenario())

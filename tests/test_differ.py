from __future__ import annotations

import hashlib
import io
import json
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest
from rich.console import Console
from typer.testing import CliRunner

from chronos.cli import app
from chronos.core.diff_view import render_diff
from chronos.core.differ import TimelineDiff, compare_timeline
from chronos.security.redactor import REDACTED
from chronos.storage.db import connect, initialize_database


@dataclass
class Timeline:
    repo: Path
    database: Path
    first: int
    second: int
    before_sha: str
    after_sha: str


def git(repo: Path, *args: str) -> str:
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
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def add_snapshot(
    database: Path,
    repo: Path,
    timestamp: str,
    sha: str | None,
    packages: dict[str, dict[str, str]],
    fingerprint: dict[str, object],
) -> int:
    with connect(database) as db:
        cursor = db.execute(
            "INSERT INTO snapshots(timestamp,repo_path,git_commit,git_branch,"
            "env_fingerprint_json) VALUES (?,?,?,?,?)",
            (timestamp, str(repo), sha, "main", json.dumps(fingerprint)),
        )
        identifier = cursor.lastrowid
        assert identifier is not None
        db.executemany(
            "INSERT INTO package_states VALUES (?,?,?,?)",
            [
                (identifier, manager, name, version)
                for manager, entries in packages.items()
                for name, version in entries.items()
            ],
        )
        return identifier


@pytest.fixture
def timeline(tmp_path: Path) -> Timeline:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init")
    (repo / "code.py").write_text("print('old')\n")
    git(repo, "add", "code.py")
    git(repo, "commit", "-m", "Initial version")
    before_sha = git(repo, "rev-parse", "HEAD")
    (repo / "code.py").write_text("print('new')\nprint('extra')\n")
    git(repo, "add", "code.py")
    git(repo, "commit", "-m", "Fix regression")
    after_sha = git(repo, "rev-parse", "HEAD")
    database = initialize_database(tmp_path / "chronos.db")
    first = add_snapshot(
        database,
        repo,
        "2026-12-22T10:00:00+00:00",
        before_sha,
        {"pip": {"pytest": "8", "removed": "1"}, "npm": {"react": "18"}},
        {
            "env_keys": ["PATH", "OLD_VAR"],
            "versions": {"python": "3.11"},
            "package_managers": ["pip", "npm"],
        },
    )
    second = add_snapshot(
        database,
        repo,
        "2026-12-23T10:00:00+00:00",
        after_sha,
        {"pip": {"pytest": "9", "added": "2"}, "npm": {"react": "19"}},
        {
            "env_keys": ["PATH", "NEW_VAR"],
            "versions": {"python": "3.12"},
            "package_managers": ["pip", "npm"],
        },
    )
    with connect(database) as db:
        db.executemany(
            "INSERT INTO shell_events(timestamp,cwd,command,exit_code) "
            "VALUES (?,?,?,?)",
            [
                ("2026-12-22T10:00:00+00:00", str(repo), "excluded at start", 0),
                ("2026-12-22T12:00:00+00:00", str(repo), "pytest -q", 1),
                ("2026-12-22T13:00:00+00:00", str(repo / "src"), "git status", 0),
                ("2026-12-22T14:00:00+00:00", "", "unknown history", None),
                (
                    "2026-12-22T15:00:00+00:00",
                    str(tmp_path / "elsewhere"),
                    "other repo",
                    1,
                ),
                (
                    "2026-12-22T15:30:00+00:00",
                    str(repo) + "-other",
                    "prefix sibling",
                    1,
                ),
                ("2026-12-23T10:00:00+00:00", str(repo), "included at end", 0),
                ("2026-12-23T10:00:01+00:00", str(repo), "after end", 0),
            ],
        )
    return Timeline(repo, database, first, second, before_sha, after_sha)


def compare(timeline: Timeline, start: str | int, end: str | int) -> TimelineDiff:
    return compare_timeline(start, end, db_path=timeline.database)


def test_structured_diff(timeline: Timeline) -> None:
    result = compare(timeline, timeline.first, timeline.second)
    assert result.start.id == timeline.first
    assert result.end.id == timeline.second
    assert result.code.available
    assert "code.py" in result.code.stat
    assert "insertion" in result.code.stat
    assert [(c.sha, c.message) for c in result.code.commits] == [
        (timeline.after_sha, "Fix regression")
    ]
    changes = {(item.manager, item.name): item for item in result.environment.packages}
    assert changes["pip", "pytest"].before == "8"
    assert changes["pip", "pytest"].after == "9"
    assert changes["pip", "pytest"].kind == "changed"
    assert changes["pip", "removed"].kind == "removed"
    assert changes["pip", "added"].kind == "added"
    assert changes["npm", "react"].kind == "changed"
    assert result.environment.env_keys_added == ["NEW_VAR"]
    assert result.environment.env_keys_removed == ["OLD_VAR"]
    assert result.environment.versions[0].before == "3.11"
    assert result.environment.versions[0].after == "3.12"
    assert TimelineDiff.model_validate_json(result.model_dump_json()) == result


def test_shell_window_scope_and_failures(timeline: Timeline) -> None:
    result = compare(timeline, timeline.first, timeline.second)
    assert [event.command for event in result.shell_commands] == [
        "pytest -q",
        "git status",
        "unknown history",
        "included at end",
    ]
    assert [event.command for event in result.shell_commands if event.failed] == [
        "pytest -q"
    ]
    assert result.shell_commands[2].exit_code is None
    assert any("attribution is unknown" in note for note in result.notes)


def test_timestamps_use_as_of_snapshots_and_actual_window(timeline: Timeline) -> None:
    result = compare(timeline, "2026-12-22T12:30:00+00:00", "2026-12-23T10:00:01+00:00")
    assert result.start.id == timeline.first
    assert result.end.id == timeline.second
    assert "pytest -q" not in [event.command for event in result.shell_commands]
    assert "after end" in [event.command for event in result.shell_commands]
    assert any("latest snapshots" in note for note in result.notes)


def test_natural_time_and_timezone(timeline: Timeline) -> None:
    now = datetime(2026, 12, 24, 9, tzinfo=UTC)
    result = compare_timeline("yesterday", "now", db_path=timeline.database, now=now)
    assert result.window_start == datetime(2026, 12, 23, tzinfo=UTC)
    assert result.window_end == now
    assert result.start.id == timeline.first
    assert result.end.id == timeline.second
    today = compare_timeline("today", "now", db_path=timeline.database, now=now)
    assert today.window_start == datetime(2026, 12, 24, tzinfo=UTC)
    relative = compare_timeline(
        "24 hours ago", "now", db_path=timeline.database, now=now
    )
    assert relative.window_start == datetime(2026, 12, 23, 9, tzinfo=UTC)
    offset = compare(timeline, "2026-12-22T15:30:00+05:30", "2026-12-23T10:00:00")
    assert offset.start.id == timeline.first
    assert offset.window_start == datetime(2026, 12, 22, 10, tzinfo=UTC)


def test_hashes_and_explicit_ids(timeline: Timeline) -> None:
    prefix = timeline.before_sha[:8]
    # All-digit abbreviated hashes use the explicit commit syntax, not snapshot IDs.
    reference = f"commit:{prefix}" if prefix.isdecimal() else prefix
    result = compare(timeline, reference, f"commit:{timeline.after_sha}")
    assert (result.start.id, result.end.id) == (timeline.first, timeline.second)
    result = compare(timeline, f"snapshot:{timeline.first}", str(timeline.second))
    assert result.start.id == timeline.first
    latest = add_snapshot(
        timeline.database,
        timeline.repo,
        "2026-12-24T10:00:00+00:00",
        timeline.after_sha,
        {},
        {"package_managers": [], "env_keys": []},
    )
    assert compare(timeline, timeline.before_sha, timeline.after_sha).end.id == latest


@pytest.mark.parametrize(
    "start,end,match",
    [
        ("2020-01-01", "now", "at or before"),
        ("99999", "now", "not found"),
        ("snapshot:nope", "now", "positive integers"),
        ("last tuesdayish", "now", "Use a snapshot"),
        ("commit:nope", "now", "hexadecimal"),
        ("commit:000000000000", "now", "No snapshot records"),
        ("2026-12-24", "2026-12-23", "not be later"),
    ],
)
def test_bad_references(timeline: Timeline, start: str, end: str, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        compare(timeline, start, end)


def test_hash_ambiguity(timeline: Timeline) -> None:
    for suffix in ("a", "b"):
        add_snapshot(
            timeline.database,
            timeline.repo,
            "2026-12-24T10:00:00+00:00",
            "abcdef0" + suffix * 33,
            {},
            {},
        )
    with pytest.raises(ValueError, match="ambiguous"):
        compare(timeline, "abcdef0", "now")


def test_no_database_or_snapshots(tmp_path: Path) -> None:
    missing = tmp_path / "missing.db"
    with pytest.raises(ValueError, match="No Chronos database"):
        compare_timeline("yesterday", "now", db_path=missing)
    assert not missing.exists()
    initialize_database(missing)
    with pytest.raises(ValueError, match="No snapshots"):
        compare_timeline("yesterday", "now", db_path=missing)


def test_multiple_repositories(timeline: Timeline, tmp_path: Path) -> None:
    other = add_snapshot(
        timeline.database,
        tmp_path / "other",
        "2026-12-23T09:00:00+00:00",
        timeline.before_sha,
        {},
        {},
    )
    with pytest.raises(ValueError, match="Multiple repositories"):
        compare(timeline, "2026-12-22T11:00:00", "2026-12-24")
    with pytest.raises(ValueError, match="selected repository"):
        compare(timeline, timeline.first, other)
    selected = compare_timeline(
        "2026-12-22T11:00:00",
        "2026-12-24",
        db_path=timeline.database,
        repo=timeline.repo,
    )
    assert selected.start.id == timeline.first
    assert compare(timeline, timeline.first, timeline.second).end.id == timeline.second


def test_identical_endpoints(timeline: Timeline) -> None:
    result = compare(timeline, timeline.first, timeline.first)
    assert result.code.available
    assert result.code.stat == ""
    assert result.code.commits == []
    assert result.shell_commands == []
    assert result.environment.packages == []
    assert result.environment.env_keys_added == []


def test_missing_git_objects_keeps_other_evidence(timeline: Timeline) -> None:
    with connect(timeline.database) as db:
        db.execute(
            "UPDATE snapshots SET git_commit=? WHERE id=?", ("f" * 40, timeline.second)
        )
    result = compare(timeline, timeline.first, timeline.second)
    assert not result.code.available
    assert result.code.note and "cannot be read" in result.code.note
    assert result.environment.packages
    assert result.shell_commands


def test_empty_git_endpoint(timeline: Timeline) -> None:
    with connect(timeline.database) as db:
        db.execute("UPDATE snapshots SET git_commit=NULL WHERE id=?", (timeline.first,))
    result = compare(timeline, timeline.first, timeline.second)
    assert not result.code.available
    assert result.code.note and "no commit" in result.code.note


def test_unknown_manager_is_not_package_removal(timeline: Timeline) -> None:
    with connect(timeline.database) as db:
        db.execute(
            "DELETE FROM package_states WHERE snapshot_id=? AND manager='npm'",
            (timeline.second,),
        )
        db.execute(
            "UPDATE snapshots SET env_fingerprint_json=? WHERE id=?",
            (
                json.dumps({"package_managers": ["pip"], "unavailable": ["npm"]}),
                timeline.second,
            ),
        )
    result = compare(timeline, timeline.first, timeline.second)
    assert result.environment.unavailable_managers == ["npm"]
    assert all(change.manager != "npm" for change in result.environment.packages)
    assert result.environment.env_keys_removed == []


def test_known_empty_manager_reports_removal(timeline: Timeline) -> None:
    with connect(timeline.database) as db:
        db.execute(
            "DELETE FROM package_states WHERE snapshot_id=? AND manager='npm'",
            (timeline.second,),
        )
    result = compare(timeline, timeline.first, timeline.second)
    change = next(item for item in result.environment.packages if item.manager == "npm")
    assert change.kind == "removed"


def test_read_only_database_and_git(timeline: Timeline) -> None:
    (timeline.repo / "code.py").write_text("uncommitted changes\n")
    index = (timeline.repo / ".git/index").read_bytes()
    head = git(timeline.repo, "rev-parse", "HEAD")
    before = hashlib.sha256(timeline.database.read_bytes()).hexdigest()
    result = compare(timeline, timeline.first, timeline.second)
    assert result.code.available
    assert before == hashlib.sha256(timeline.database.read_bytes()).hexdigest()
    assert index == (timeline.repo / ".git/index").read_bytes()
    assert head == git(timeline.repo, "rev-parse", "HEAD")
    assert (timeline.repo / "code.py").read_text() == "uncommitted changes\n"


def test_redaction_and_literal_rich_rendering(timeline: Timeline) -> None:
    with connect(timeline.database) as db:
        db.execute(
            "INSERT INTO shell_events(timestamp,cwd,command,exit_code) "
            "VALUES (?,?,?,?)",
            ("2026-12-22T16:00:00+00:00", "", "TOKEN=never-output-this", 2),
        )
        db.execute(
            "INSERT INTO shell_events(timestamp,cwd,command) VALUES (?,?,?)",
            ("2026-12-22T17:00:00+00:00", "", "echo [bold]literal[/bold]"),
        )
    result = compare(timeline, timeline.first, timeline.second)
    assert "never-output-this" not in result.model_dump_json()
    output = io.StringIO()
    render_diff(result, Console(file=output, width=160, color_system=None))
    rendered = output.getvalue()
    assert "FAILED (1)" in rendered
    assert "FAILED (2)" in rendered
    assert "Unknown" in rendered
    assert "[bold]literal[/bold]" in rendered
    assert REDACTED in rendered
    assert "never-output-this" not in rendered


def test_cli(timeline: Timeline, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHRONOS_DB_PATH", str(timeline.database))
    runner = CliRunner()
    result = runner.invoke(
        app, ["diff", "--from", str(timeline.first), "--to", str(timeline.second)]
    )
    assert result.exit_code == 0, result.output
    for text in (
        "Timeline comparison",
        "Code changes",
        "Environment drift",
        "FAILED (1)",
    ):
        assert text in result.output
    result = runner.invoke(
        app, ["diff", "--from", str(timeline.second), "--to", str(timeline.first)]
    )
    assert result.exit_code == 1
    assert "start must not be later" in result.output
    assert runner.invoke(app, ["diff"]).exit_code != 0


def test_shell_offset_timestamps_and_parent_paths(timeline: Timeline) -> None:
    with connect(timeline.database) as db:
        db.executemany(
            "INSERT INTO shell_events(timestamp,cwd,command,exit_code) "
            "VALUES (?,?,?,?)",
            [
                ("2026-12-23T15:30:00+05:30", str(timeline.repo), "offset at end", 0),
                (
                    "2026-12-22T16:00:00Z",
                    str(timeline.repo / ".." / "outside"),
                    "outside",
                    1,
                ),
                ("2026-12-22T16:00:00Z", str(timeline.repo), "signal failure", -9),
            ],
        )
    result = compare(timeline, timeline.first, timeline.second)
    commands = {event.command: event for event in result.shell_commands}
    assert "offset at end" in commands
    assert "outside" not in commands
    assert commands["signal failure"].failed


def test_git_external_helpers_are_not_executed(
    timeline: Timeline, tmp_path: Path
) -> None:
    marker = tmp_path / "executed"
    helper = tmp_path / "helper.sh"
    helper.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
    helper.chmod(0o755)
    git(timeline.repo, "config", "diff.external", str(helper))
    git(timeline.repo, "config", "diff.custom.textconv", str(helper))
    (timeline.repo / ".gitattributes").write_text("*.py diff=custom\n")
    result = compare(timeline, timeline.first, timeline.second)
    assert result.code.available
    assert not marker.exists()


def test_sensitive_git_messages_are_redacted(timeline: Timeline) -> None:
    (timeline.repo / "code.py").write_text("print('third')\n")
    git(timeline.repo, "add", "code.py")
    git(timeline.repo, "commit", "-m", "TOKEN=never-display-commit-value")
    sha = git(timeline.repo, "rev-parse", "HEAD")
    third = add_snapshot(
        timeline.database,
        timeline.repo,
        "2026-12-24T10:00:00Z",
        sha,
        {},
        {"package_managers": ["pip"], "env_keys": []},
    )
    result = compare(timeline, timeline.second, third)
    assert result.code.commits[0].message == REDACTED
    assert "never-display-commit-value" not in result.model_dump_json()


def test_legacy_manager_coverage_is_unknown(timeline: Timeline) -> None:
    with connect(timeline.database) as db:
        db.execute(
            "DELETE FROM package_states WHERE snapshot_id=? AND manager='npm'",
            (timeline.second,),
        )
        db.execute(
            "UPDATE snapshots SET env_fingerprint_json='{}' WHERE id=?",
            (timeline.second,),
        )
    result = compare(timeline, timeline.first, timeline.second)
    assert "npm" in result.environment.unavailable_managers
    assert all(item.manager != "npm" for item in result.environment.packages)

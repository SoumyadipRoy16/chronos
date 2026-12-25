from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from chronos.cli import app
from chronos.collectors import env_collector, shell_collector
from chronos.collectors.env_collector import EnvironmentState, diff_packages
from chronos.collectors.git_collector import collect_git
from chronos.collectors.shell_collector import ingest_history, parse_history
from chronos.core import snapshot
from chronos.security.redactor import REDACTED, redact, redact_text
from chronos.storage.db import SCHEMA_VERSION, connect, initialize_database, search


@pytest.mark.parametrize(
    "command",
    [
        "API_KEY=supersecret pytest",
        "export access_token='one two'",
        'curl -H "Authorization: Bearer abc123" host',
        'curl --data \'{"password": "hello"}\' host',
        'export AWS_CREDENTIAL="first\nsecond"',
        "mysql -pmyvalue",
        "curl -u joe:example host",
        "curl https://joe:example@host/path",
        "echo sk-abcdefghijklmnop",
        "echo ghp_abcdefghijklmno",
        "echo eyJabc.abcdef.abcdef",
        "cat .env | grep SECRET",
        "curl --header 'X-API-Key: foo' host",
        "PASSWORD = 'spaced value'",
    ],
)
def test_strict_redaction(command: str) -> None:
    assert redact_text(command) == REDACTED


def test_recursive_redaction() -> None:
    result = redact(
        {
            "API_KEY": "rawvalue",
            "nested": [{"PASSWORD": "other"}],
            "safe": "pytest -q",
            "url": "https://me:pass@host",
        }
    )
    assert result == {
        "API_KEY": REDACTED,
        "nested": [{"PASSWORD": REDACTED}],
        "safe": "pytest -q",
        "url": REDACTED,
    }


def test_bash_parser() -> None:
    events = parse_history(
        "ls\n#1700000000\necho one\necho two\n#1700000001\npytest\n", "bash"
    )
    assert [event.command for event in events] == ["ls", "echo one\necho two", "pytest"]
    assert events[0].timestamp is None
    assert events[1].timestamp == "2023-11-14T22:13:20+00:00"
    assert parse_history("incomplete", "bash") == []


def test_zsh_parser() -> None:
    events = parse_history(
        ": 1700000000:2;pytest\n: 1700000001:0;echo one\\\ntwo\n", "zsh"
    )
    assert events[0].duration_ms == 2000
    assert events[1].command == "echo one\ntwo"
    assert parse_history("echo unfinished\\\n", "zsh") == []


def test_fish_parser() -> None:
    events = parse_history(
        "- cmd: echo one\\ntwo\\\\path\n  when: 1700000000\n"
        "  paths:\n    - /tmp\n- cmd: pending\n",
        "fish",
    )
    assert len(events) == 1
    assert events[0].command == "echo one\ntwo\\path"
    assert events[0].timestamp == "2023-11-14T22:13:20+00:00"


@pytest.mark.parametrize(
    "shell,initial,appended",
    [
        ("bash", "ls\nls\n", "pytest\n"),
        ("zsh", ": 1700000000:0;ls\n", ": 1700000001:0;pytest\n"),
        (
            "fish",
            "- cmd: ls\n  when: 1700000000\n",
            "- cmd: pytest\n  when: 1700000001\n",
        ),
    ],
)
def test_idempotency_and_rotation(
    tmp_path: Path, shell: str, initial: str, appended: str
) -> None:
    history, database = tmp_path / "history", tmp_path / "db"
    history.write_text(initial)
    first = ingest_history(history, shell, db_path=database)
    assert first == (2 if shell == "bash" else 1)
    assert ingest_history(history, shell, db_path=database) == 0
    history.write_text(initial + appended)
    assert ingest_history(history, shell, db_path=database) == 1
    assert ingest_history(history, shell, db_path=database) == 0
    history.write_text(appended)
    assert ingest_history(history, shell, db_path=database) == 0
    history.write_text(initial + appended)
    assert ingest_history(history, shell, db_path=database) == 0
    with connect(database) as db:
        assert (
            db.execute("SELECT count(*) FROM shell_events").fetchone()[0] == first + 1
        )
        assert len(search(db, "pytest")) == 1
        assert db.execute("SELECT byte_offset FROM history_sources").fetchone()[
            0
        ] == len(initial + appended)


def test_partial_history_and_secret_persistence(tmp_path: Path) -> None:
    history, database = tmp_path / "history", tmp_path / "db"
    history.write_text("pytest\nexport TOKEN=super-sensitive-value\npart")
    assert ingest_history(history, "bash", db_path=database) == 2
    with history.open("a") as file:
        file.write("ial\n")
    assert ingest_history(history, "bash", db_path=database) == 1
    with connect(database) as db:
        commands = [r[0] for r in db.execute("SELECT command FROM shell_events")]
        assert commands == ["pytest", REDACTED, "partial"]
        assert "super-sensitive-value" not in "\n".join(db.iterdump())
        assert search(db, "sensitive") == []
    assert b"super-sensitive-value" not in database.read_bytes()


def test_ingestion_rolls_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    history, database = tmp_path / "history", tmp_path / "db"
    history.write_text("first\nsecond\n")
    original = shell_collector.redact_text

    def fail_second(value: str) -> str:
        if value == "second":
            raise RuntimeError("simulated interruption")
        return original(value)

    monkeypatch.setattr(shell_collector, "redact_text", fail_second)
    with pytest.raises(RuntimeError):
        ingest_history(history, "bash", db_path=database)
    with connect(database) as db:
        assert db.execute("SELECT count(*) FROM shell_events").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM history_sources").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM timeline_fts").fetchone()[0] == 0
    monkeypatch.setattr(shell_collector, "redact_text", original)
    assert ingest_history(history, "bash", db_path=database) == 2


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    subprocess.run(["git", "init", str(path)], check=True, capture_output=True)
    (path / "example.txt").write_text("first\n")
    subprocess.run(
        ["git", "-C", str(path), "add", "."], check=True, capture_output=True
    )
    subprocess.run(
        [
            "git",
            "-C",
            str(path),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-m",
            "Initial regression fixture",
        ],
        check=True,
        capture_output=True,
    )
    return path


def test_git_read_only_and_detached(repo: Path) -> None:
    (repo / "example.txt").write_text("changed\n")
    (repo / "new.txt").write_text("new\n")
    index_before = (repo / ".git/index").read_bytes()
    state = collect_git(repo)
    assert state.repo_path == str(repo)
    assert state.commit and state.branch
    assert len(state.dirty_files) == 2
    assert state.commits[0][1] == "Initial regression fixture"
    assert (repo / ".git/index").read_bytes() == index_before
    subprocess.run(
        ["git", "-C", str(repo), "checkout", "--detach"],
        check=True,
        capture_output=True,
    )
    assert collect_git(repo).branch is None


def test_empty_and_non_repository(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        collect_git(tmp_path)
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    state = collect_git(tmp_path)
    assert state.commit is None
    assert state.commits == []


def test_environment_unavailable_and_privacy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PRIVATE_TEST_VALUE", "never-persist-me")
    monkeypatch.setattr(env_collector.shutil, "which", lambda name: None)
    monkeypatch.setattr(env_collector.importlib.metadata, "distributions", lambda: [])

    def denied(**kwargs: str) -> list:
        raise env_collector.psutil.AccessDenied()

    monkeypatch.setattr(env_collector.psutil, "net_connections", denied)
    state = env_collector.collect_environment(tmp_path)
    assert "PRIVATE_TEST_VALUE" in state.fingerprint["env_keys"]
    assert "never-persist-me" not in json.dumps(state.fingerprint)
    assert "ports" in state.fingerprint["unavailable"]
    assert state.packages == {"pip": {}}


def test_environment_tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(env_collector.shutil, "which", lambda name: name)
    monkeypatch.setattr(env_collector.importlib.metadata, "distributions", lambda: [])

    def run(command: list[str], **kwargs: object) -> SimpleNamespace:
        if command[1:3] == ["pip", "list"]:
            output = '[{"name": "pytest", "version": "8"}]'
        elif command[0] == "npm":
            output = '{"dependencies": {"react": {"version": "19"}}}'
        else:
            output = "runtime 1.0"
        return SimpleNamespace(stdout=output, returncode=0)

    monkeypatch.setattr(env_collector.subprocess, "run", run)
    monkeypatch.setattr(
        env_collector.psutil,
        "net_connections",
        lambda **kw: [
            SimpleNamespace(status="LISTEN", laddr=SimpleNamespace(port=8000)),
            SimpleNamespace(status="ESTABLISHED", laddr=SimpleNamespace(port=5000)),
        ],
    )
    state = env_collector.collect_environment(tmp_path)
    assert state.packages["uv"] == {"pytest": "8"}
    assert state.packages["npm"] == {"react": "19"}
    assert state.fingerprint["listening_ports"] == [8000]


def test_snapshot_diff_and_redaction(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "db"
    before = {"pip": {"pytest": "8", "old": "1"}}
    after = {"pip": {"pytest": "9", "new": "2"}}
    current = EnvironmentState({"TOKEN": "hidden-env-value"}, before)
    monkeypatch.setattr(snapshot, "collect_environment", lambda path: current)
    first = snapshot.take_snapshot(repo, db_path=database)
    current = EnvironmentState({"TOKEN": "hidden-env-value"}, after)
    second = snapshot.take_snapshot(repo, db_path=database)
    assert second != first
    changes = diff_packages(before, after)
    assert changes == {
        "added": [{"manager": "pip", "name": "new", "version": "2"}],
        "removed": [{"manager": "pip", "name": "old", "version": "1"}],
        "changed": [{"manager": "pip", "name": "pytest", "before": "8", "after": "9"}],
    }
    with connect(database) as db:
        assert "hidden-env-value" not in "\n".join(db.iterdump())
        assert len(search(db, "regression")) == 2
        row = db.execute(
            "SELECT package_diff FROM timeline_fts "
            "WHERE source_type='packages' AND source_id=?",
            (second,),
        ).fetchone()
        assert json.loads(row[0]) == changes
        assert db.execute("SELECT count(*) FROM package_states").fetchone()[0] == 4


def test_migration(tmp_path: Path) -> None:
    database = initialize_database(tmp_path / "db")
    with connect(database) as db:
        db.execute("DROP TABLE history_ingestions")
        db.execute("DROP TABLE history_sources")
        db.execute("DROP TABLE git_commits")
        db.execute("PRAGMA user_version=1")
        db.execute(
            "INSERT INTO shell_events(timestamp,cwd,command) VALUES ('now','','pytest')"
        )
    initialize_database(database)
    with connect(database) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert db.execute("SELECT command FROM shell_events").fetchone()[0] == "pytest"
        assert db.execute("SELECT count(*) FROM history_sources").fetchone()[0] == 0


def test_cli_ingest_and_snapshot(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CHRONOS_DB_PATH", str(tmp_path / "db"))
    history = tmp_path / "history"
    history.write_text("pytest\n")
    runner = CliRunner()
    args = ["ingest", "--shell", "bash", "--history-file", str(history)]
    assert "1 new" in runner.invoke(app, args).output
    assert "0 new" in runner.invoke(app, args).output
    monkeypatch.setattr(
        snapshot, "collect_environment", lambda path: EnvironmentState({}, {})
    )
    result = runner.invoke(app, ["snapshot", "--repo", str(repo)])
    assert result.exit_code == 0, result.output
    assert "Created snapshot" in result.output
    assert runner.invoke(app, ["ingest", "--shell", "invalid"]).exit_code != 0
    assert (
        runner.invoke(
            app, ["ingest", "--history-file", str(tmp_path / "missing")]
        ).exit_code
        == 1
    )


@pytest.mark.parametrize(
    "command",
    [
        "export PASSWORD='first-secret\nsecond-secret'\n",
        'curl --data @- <<EOF\n{"password": "second-secret"}\nEOF\n',
        "export TOKEN=\\\nsecond-secret\n",
    ],
)
def test_multiline_secrets_never_persist(tmp_path: Path, command: str) -> None:
    history, database = tmp_path / "history", tmp_path / "db"
    history.write_text(command + "pytest\n")
    assert ingest_history(history, "bash", db_path=database) == 2
    with connect(database) as db:
        assert "second-secret" not in "\n".join(db.iterdump())
        assert [row[0] for row in db.execute("SELECT command FROM shell_events")] == [
            REDACTED,
            "pytest",
        ]
    assert b"second-secret" not in database.read_bytes()


def test_unfinished_quoted_command_waits(tmp_path: Path) -> None:
    history, database = tmp_path / "history", tmp_path / "db"
    history.write_text("export TOKEN='first\n")
    assert ingest_history(history, "bash", db_path=database) == 0
    with history.open("a") as file:
        file.write("second'\n")
    assert ingest_history(history, "bash", db_path=database) == 1
    with connect(database) as db:
        assert db.execute("SELECT command FROM shell_events").fetchone()[0] == REDACTED


def test_snapshot_masks_all_evidence(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from chronos.collectors.git_collector import GitState

    database = tmp_path / "db"
    git = GitState(
        str(repo),
        "abc123",
        "TOKEN=branch-value",
        ["API_KEY=file-value"],
        [("abc123", "Fix PASSWORD=commit-value")],
    )
    environment = EnvironmentState(
        {"nested": {"AUTH": "env-value"}},
        {"pip": {"example": "https://me:package-value@host"}},
    )
    monkeypatch.setattr(snapshot, "collect_git", lambda path: git)
    monkeypatch.setattr(snapshot, "collect_environment", lambda path: environment)
    snapshot.take_snapshot(repo, db_path=database)
    with connect(database) as db:
        dump = "\n".join(db.iterdump())
        for secret in (
            "branch-value",
            "file-value",
            "commit-value",
            "env-value",
            "package-value",
        ):
            assert secret not in dump
            assert secret.encode() not in database.read_bytes()
        assert db.execute("SELECT message FROM git_commits").fetchone()[0] == REDACTED


def test_unavailable_manager_does_not_report_removals(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "db"
    current = EnvironmentState({}, {"npm": {"react": "19"}, "pip": {}})
    monkeypatch.setattr(snapshot, "collect_environment", lambda path: current)
    snapshot.take_snapshot(repo, db_path=database)
    current = EnvironmentState({"unavailable": ["npm"]}, {"pip": {}})
    second = snapshot.take_snapshot(repo, db_path=database)
    with connect(database) as db:
        assert (
            db.execute(
                "SELECT count(*) FROM timeline_fts "
                "WHERE source_type='packages' AND source_id=?",
                (second,),
            ).fetchone()[0]
            == 0
        )

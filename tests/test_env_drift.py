from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from rich.console import Console
from typer.testing import CliRunner

from chronos.cli import app
from chronos.collectors import env_collector
from chronos.collectors.env_collector import (
    LOCKFILES,
    collect_containers,
    collect_lockfiles,
)
from chronos.core.diff_view import render_diff
from chronos.core.differ import TimelineDiff, compare_timeline
from chronos.core.snapshot import take_snapshot
from chronos.storage.db import connect, initialize_database
from chronos.tui.timeline import inspect_entry, load_timeline


@pytest.mark.parametrize("name", LOCKFILES)
def test_lockfile_digests_only(tmp_path: Path, name: str) -> None:
    contents = b"API_KEY=synthetic-private-value\n\x00binary bytes"
    (tmp_path / name).write_bytes(contents)
    (tmp_path / ".env").write_text("PASSWORD=do-not-read")
    result = collect_lockfiles(tmp_path)
    assert result[name] == hashlib.sha256(contents).hexdigest()
    assert all(value is None for key, value in result.items() if key != name)
    assert "synthetic-private-value" not in json.dumps(result)
    assert ".env" not in result
    (tmp_path / name).write_bytes(contents + b"changed")
    assert collect_lockfiles(tmp_path)[name] != result[name]
    (tmp_path / name).unlink()
    assert collect_lockfiles(tmp_path)[name] is None


def test_unreadable_and_unsafe_files_are_unobserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    external = tmp_path / "private"
    external.write_text("secret contents")
    (tmp_path / "uv.lock").symlink_to(external)
    (tmp_path / "poetry.lock").mkdir()
    os.mkfifo(tmp_path / "Cargo.lock")
    (tmp_path / "Dockerfile").write_text("longer than bound")
    monkeypatch.setattr(env_collector, "MAX_LOCKFILE_BYTES", 8)
    original = env_collector.os.open

    def denied(path: Path, flags: int) -> int:
        if Path(path).name == "package-lock.json":
            raise PermissionError("synthetic-private-value")
        return original(path, flags)

    monkeypatch.setattr(env_collector.os, "open", denied)
    result = collect_lockfiles(tmp_path)
    for name in (
        "uv.lock",
        "poetry.lock",
        "Cargo.lock",
        "Dockerfile",
        "package-lock.json",
    ):
        assert name not in result
    assert result["docker-compose.yml"] is None
    assert "synthetic-private-value" not in repr(result)


@pytest.fixture
def docker(monkeypatch: pytest.MonkeyPatch) -> Mock:
    monkeypatch.delenv("CHRONOS_COLLECT_DOCKER", raising=False)
    monkeypatch.setattr(env_collector.shutil, "which", lambda name: "/bin/docker")
    run = Mock(
        return_value=SimpleNamespace(
            returncode=0, stdout='"web"\t"nginx:1.27"\n"db"\t"postgres:17"\n'
        )
    )
    monkeypatch.setattr(env_collector.subprocess, "run", run)
    return run


def test_docker_names_and_image_tags_only(tmp_path: Path, docker: Mock) -> None:
    assert collect_containers(tmp_path) == {"db": "postgres:17", "web": "nginx:1.27"}
    args = docker.call_args.args[0]
    assert args == ["/bin/docker", "ps", "--format", "{{json .Names}}\t{{json .Image}}"]
    assert docker.call_args.kwargs["timeout"] == 3
    assert "shell" not in docker.call_args.kwargs
    docker.return_value.stdout = ""
    assert collect_containers(tmp_path) == {}


@pytest.mark.parametrize(
    "output",
    [
        "not json",
        '"web"\t123\n',
        'null\t"nginx:1"\n',
        '""\t"nginx:1"\n',
        '"web"\t"nginx:1"\n"web"\t"nginx:2"\n',
        '"TOKEN=synthetic-private-value"\t"nginx:1"\n',
    ],
)
def test_docker_bad_or_sensitive_identity_is_unknown(
    tmp_path: Path, docker: Mock, output: str
) -> None:
    docker.return_value.stdout = output
    assert collect_containers(tmp_path) is None


def test_docker_image_redaction(tmp_path: Path, docker: Mock) -> None:
    docker.return_value.stdout = (
        '"web"\t"https://user:synthetic-private-value@host/image"\n'
    )
    assert collect_containers(tmp_path) == {"web": "[REDACTED]"}


@pytest.mark.parametrize("failure", [OSError(), subprocess.TimeoutExpired("docker", 3)])
def test_docker_errors_are_optional(
    tmp_path: Path, docker: Mock, failure: Exception
) -> None:
    docker.side_effect = failure
    assert collect_containers(tmp_path) is None


def test_docker_failed_exit_missing_binary_and_opt_out(
    tmp_path: Path, docker: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    docker.return_value.returncode = 1
    assert collect_containers(tmp_path) is None
    docker.reset_mock()
    monkeypatch.setattr(env_collector.shutil, "which", lambda name: None)
    assert collect_containers(tmp_path) is None
    docker.assert_not_called()
    monkeypatch.setenv("CHRONOS_COLLECT_DOCKER", "0")
    which = Mock()
    monkeypatch.setattr(env_collector.shutil, "which", which)
    assert collect_containers(tmp_path) is None
    which.assert_not_called()


def record(
    database: Path, repo: Path, index: int, fingerprint: dict[str, object]
) -> None:
    with connect(database) as db:
        db.execute(
            "INSERT INTO snapshots(id,timestamp,repo_path,env_fingerprint_json) "
            "VALUES (?,?,?,?)",
            (
                index,
                f"2026-12-{20 + index}T12:00:00Z",
                str(repo),
                json.dumps(fingerprint),
            ),
        )


def fingerprints() -> tuple[dict[str, object], dict[str, object]]:
    before = dict.fromkeys(LOCKFILES)
    after = dict.fromkeys(LOCKFILES)
    before.update({"uv.lock": "a" * 64, "Cargo.lock": "b" * 64})
    after.update({"uv.lock": "c" * 64, "Dockerfile": "d" * 64})
    return (
        {"lockfiles": before, "containers": {"web": "nginx:1", "old": "busybox:1"}},
        {"lockfiles": after, "containers": {"web": "nginx:2", "db": "postgres:17"}},
    )


@pytest.fixture
def timeline(tmp_path: Path) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    repo.mkdir()
    database = initialize_database(tmp_path / "db")
    for index, fingerprint in enumerate(fingerprints(), 1):
        record(database, repo, index, fingerprint)
    return database, repo


def test_artifact_diff_and_serialization(timeline: tuple[Path, Path]) -> None:
    database, _ = timeline
    result = compare_timeline(1, 2, db_path=database)
    changes = {change.name: change for change in result.environment.lockfiles}
    assert changes["uv.lock"].kind == "changed"
    assert changes["uv.lock"].before == "a" * 64
    assert changes["uv.lock"].after == "c" * 64
    assert changes["Cargo.lock"].kind == "removed"
    assert changes["Dockerfile"].kind == "added"
    assert len(changes) == 3
    containers = {change.name: change for change in result.environment.containers}
    assert containers["web"].kind == "changed"
    assert containers["web"].after == "nginx:2"
    assert containers["old"].kind == "removed"
    assert containers["db"].kind == "added"
    assert result.environment.containers_available
    assert not result.environment.unavailable_lockfiles
    assert TimelineDiff.model_validate_json(result.model_dump_json()) == result
    unchanged = compare_timeline(1, 1, db_path=database)
    assert not unchanged.environment.lockfiles
    assert not unchanged.environment.containers


@pytest.mark.parametrize(
    "fingerprint",
    [{}, {"lockfiles": {}, "containers": None}, {"lockfiles": "bad", "containers": []}],
)
def test_legacy_and_unavailable_never_infer_removals(
    timeline: tuple[Path, Path], fingerprint: dict[str, object]
) -> None:
    database, _ = timeline
    with connect(database) as db:
        db.execute(
            "UPDATE snapshots SET env_fingerprint_json=? WHERE id=2",
            (json.dumps(fingerprint),),
        )
    result = compare_timeline(1, 2, db_path=database).environment
    assert result.lockfiles == []
    assert result.containers == []
    assert not result.containers_available
    assert set(result.unavailable_lockfiles) == set(LOCKFILES)
    assert any("Docker comparison unavailable" in note for note in result.notes)


def test_only_known_files_compared_and_redacted_images_not_reported(
    timeline: tuple[Path, Path],
) -> None:
    database, _ = timeline
    before, after = fingerprints()
    after["lockfiles"].pop("Cargo.lock")
    after["lockfiles"]["Dockerfile"] = "API_KEY=synthetic-private-value"
    after["containers"]["web"] = "PASSWORD=synthetic-private-value"
    with connect(database) as db:
        db.execute(
            "UPDATE snapshots SET env_fingerprint_json=? WHERE id=2",
            (json.dumps(after),),
        )
    result = compare_timeline(1, 2, db_path=database)
    assert [change.name for change in result.environment.lockfiles] == ["uv.lock"]
    assert "web" not in [change.name for change in result.environment.containers]
    assert "synthetic-private-value" not in result.model_dump_json()


def test_observed_empty_docker_means_removal(timeline: tuple[Path, Path]) -> None:
    database, _ = timeline
    with connect(database) as db:
        db.execute(
            "UPDATE snapshots SET env_fingerprint_json=? WHERE id=2",
            ('{"containers": {}}',),
        )
    result = compare_timeline(1, 2, db_path=database).environment
    assert result.containers_available
    assert {change.kind for change in result.containers} == {"removed"}


def test_cli_and_tui_inspector_show_changes(
    timeline: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    database, repo = timeline
    monkeypatch.setenv("CHRONOS_DB_PATH", str(database))
    output = CliRunner().invoke(app, ["diff", "--from", "1", "--to", "2"])
    assert output.exit_code == 0, output.output
    for label in (
        "SHA-256",
        "uv.lock",
        "Dockerfile",
        "Docker image",
        "nginx:2",
        "postgres:17",
    ):
        assert label in output.output
    stream = io.StringIO()
    render_diff(
        compare_timeline(1, 2, db_path=database), Console(file=stream, width=320)
    )
    assert "a" * 64 in stream.getvalue()
    entries = load_timeline(database, repo).entries
    _, text = inspect_entry(
        database, next(entry for entry in entries if entry.key == "snapshot:2")
    )
    assert "SHA-256: uv.lock" in text
    assert "nginx:1 → nginx:2 (changed)" in text
    assert "Cargo.lock" in text and "(removed)" in text
    _, first = inspect_entry(
        database, next(entry for entry in entries if entry.key == "snapshot:1")
    )
    assert "a" * 64 in first
    assert "web: nginx:1" in first


def test_snapshot_persists_only_digests_and_sanitized_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    monkeypatch.setattr(env_collector.shutil, "which", lambda name: None)
    monkeypatch.setattr(env_collector.importlib.metadata, "distributions", lambda: [])
    monkeypatch.setattr(env_collector.psutil, "net_connections", lambda **kwargs: [])
    containers = Mock(side_effect=[{"web": "nginx:1"}, {"web": "nginx:2"}])
    monkeypatch.setattr(env_collector, "collect_containers", containers)
    database = tmp_path / "chronos.db"
    source = tmp_path / "uv.lock"
    source.write_text("API_KEY=synthetic-private-value")
    take_snapshot(tmp_path, db_path=database)
    source.write_text("API_KEY=synthetic-private-value\nnew dependency")
    take_snapshot(tmp_path, db_path=database)
    with connect(database) as db:
        dump = "\n".join(db.iterdump())
        assert "synthetic-private-value" not in dump
        assert "new dependency" not in dump
    assert b"synthetic-private-value" not in database.read_bytes()
    result = compare_timeline(1, 2, db_path=database)
    assert result.environment.lockfiles[0].name == "uv.lock"
    assert result.environment.containers[0].after == "nginx:2"

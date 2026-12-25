from __future__ import annotations

import io
import json
import os
import sqlite3
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest
from rich.console import Console
from typer.testing import CliRunner

from chronos.cli import app
from chronos.core import doctor
from chronos.core.doctor import Check
from chronos.core.git_hooks import HOOK_NAMES, manage_hooks
from chronos.storage.db import SCHEMA_VERSION, initialize_database


@pytest.fixture(autouse=True)
def isolated_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    for name in ("CHRONOS_MODEL", "OLLAMA_API_BASE", "CHRONOS_SHELL_HOOK"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CHRONOS_DB_PATH", str(tmp_path / "data/chronos.db"))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


def test_real_fts5_and_missing_database_create_no_state(tmp_path: Path) -> None:
    assert doctor.check_fts5().status == "OK"
    missing = tmp_path / "missing/db"
    assert doctor.check_database(missing, timeout=1)[0].status == "WARN"
    assert not missing.parent.exists()


def test_unavailable_fts5(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        doctor.sqlite3, "connect", Mock(side_effect=sqlite3.OperationalError)
    )
    result = doctor.check_fts5()
    assert result.status == "FAIL"
    assert "FTS5" in result.hint


@pytest.mark.parametrize(
    "version,status", [(SCHEMA_VERSION, "OK"), (1, "WARN"), (99, "FAIL")]
)
def test_schema_checks_never_migrate(tmp_path: Path, version: int, status: str) -> None:
    path = initialize_database(tmp_path / "db?special#name")
    with sqlite3.connect(path) as db:
        db.execute(f"PRAGMA user_version={version}")
    before = path.read_bytes()
    result = doctor.check_database(path, timeout=1)
    assert result[0].status == status
    assert result[-1].name == "DB integrity"
    assert result[-1].status == "OK"
    assert path.read_bytes() == before


def test_corrupt_and_incomplete_database(tmp_path: Path) -> None:
    corrupt = tmp_path / "corrupt"
    corrupt.write_text("not a database; TOKEN=synthetic-secret")
    result = doctor.check_database(corrupt, timeout=1)
    assert result[0].status == "FAIL"
    assert "synthetic-secret" not in repr(result)
    incomplete = initialize_database(tmp_path / "incomplete")
    with sqlite3.connect(incomplete) as db:
        db.execute("DROP TABLE hook_events")
    assert any(
        check.status == "FAIL" for check in doctor.check_database(incomplete, timeout=1)
    )


def test_integrity_failure_and_query_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    database = tmp_path / "db"
    database.touch()
    connection = Mock()
    version, tables, integrity = Mock(), Mock(), Mock()
    version.fetchone.return_value = (1,)
    tables.__iter__ = Mock(return_value=iter([]))
    integrity.fetchall.return_value = [("synthetic corruption detail",)]
    connection.execute.side_effect = [None, version, tables, integrity]
    connect = Mock(return_value=connection)
    monkeypatch.setattr(doctor.sqlite3, "connect", connect)
    checks = doctor.check_database(database, timeout=0.1)
    assert checks[-1].status == "FAIL"
    assert "synthetic corruption detail" not in repr(checks)
    assert "mode=ro" in connect.call_args.args[0]
    assert connection.execute.call_args_list[0].args == ("PRAGMA query_only=ON",)
    connection.close.assert_called_once()


@pytest.mark.parametrize("shell", ["bash", "zsh", "fish", "powershell", ""])
def test_shell_signals_are_explicit_not_guesses(
    shell: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CHRONOS_SHELL_HOOK", shell)
    checks = doctor.check_shell_hooks()
    for check in checks:
        assert (check.status == "OK") == check.name.lower().startswith(shell or "none")
        if check.status == "OK":
            assert "not independently verified" in check.detail
    if shell != "fish":
        fish = next(check for check in checks if check.name == "Fish hook")
        assert "chronos hook fish | source" in fish.hint


def test_hook_status_no_creation_then_install_and_disable(tmp_path: Path) -> None:
    subprocess.run(
        ["git", "-c", "init.templateDir=", "init", "-q", str(tmp_path)], check=True
    )
    directory = tmp_path / ".git/hooks"
    checks = doctor.check_git_hooks(tmp_path)
    assert len(checks) == 3
    assert all(check.status == "WARN" for check in checks)
    assert not directory.exists()
    manage_hooks(tmp_path, install=True)
    assert all(check.status == "OK" for check in doctor.check_git_hooks(tmp_path))
    (directory / HOOK_NAMES[0]).chmod(0o644)
    assert doctor.check_git_hooks(tmp_path)[0].status == "WARN"
    (directory / HOOK_NAMES[1]).write_text("# >>> chronos-hook >>>\n")
    assert doctor.check_git_hooks(tmp_path)[1].status == "WARN"


def test_non_repository_is_warning(tmp_path: Path) -> None:
    assert doctor.check_git_hooks(tmp_path)[0].status == "WARN"


def response_factory(
    monkeypatch: pytest.MonkeyPatch, payload: bytes, status: int = 200
) -> Mock:
    connection = Mock()
    response = connection.getresponse.return_value
    response.status = status
    response.read.return_value = payload
    factory = Mock(return_value=connection)
    monkeypatch.setattr(doctor.http.client, "HTTPConnection", factory)
    return factory


@pytest.mark.parametrize("name", ["llama3.2", "llama3.2:latest"])
def test_ollama_reachable_with_configured_model(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = response_factory(
        monkeypatch, json.dumps({"models": [{"name": name}]}).encode()
    )
    check = doctor.check_ollama(timeout=0.25)
    assert check.status == "OK"
    factory.assert_called_once_with("localhost", port=11434, timeout=0.25)
    factory.return_value.request.assert_called_once_with("GET", "/api/tags")
    factory.return_value.close.assert_called_once()


@pytest.mark.parametrize(
    "payload,status",
    [
        (b"not json TOKEN=synthetic-secret", 200),
        (b"{}", 200),
        (b"[]", 200),
        (b'{"models": []}', 200),
        (b"{}", 500),
        (b"{}", 302),
        (b"x" * (1024 * 1024 + 1), 200),
    ],
)
def test_bad_ollama_responses_are_bounded_warnings(
    payload: bytes,
    status: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory = response_factory(monkeypatch, payload, status)
    check = doctor.check_ollama(timeout=1)
    assert check.status == "WARN"
    assert "synthetic-secret" not in repr(check)
    factory.return_value.close.assert_called_once()


def test_unreachable_ollama_is_optional(monkeypatch: pytest.MonkeyPatch) -> None:
    factory = response_factory(monkeypatch, b"{}")
    factory.return_value.request.side_effect = TimeoutError()
    assert doctor.check_ollama(timeout=0.1).status == "WARN"
    factory.return_value.close.assert_called_once()


@pytest.mark.parametrize(
    "url",
    [
        "https://example.invalid",
        "http://user:synthetic-secret@localhost:11434",
        "http://localhost:11434/?api_key=synthetic-secret",
        "file:///tmp/private",
        "http://localhost:11434/private",
        "http://localhost:11434/#fragment",
    ],
)
def test_doctor_never_contacts_cloud_or_credential_urls(
    url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OLLAMA_API_BASE", url)
    factory = response_factory(monkeypatch, b"{}")
    result = doctor.check_ollama(timeout=1)
    assert result.status == "WARN"
    assert "synthetic-secret" not in repr(result)
    factory.assert_not_called()


def test_cloud_model_and_invalid_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = response_factory(monkeypatch, b"{}")
    monkeypatch.setenv("CHRONOS_MODEL", "openai/gpt-4o-mini")
    assert doctor.check_ollama(timeout=1).status == "SKIP"
    factory.assert_not_called()
    monkeypatch.delenv("CHRONOS_MODEL")
    config = tmp_path / ".chronos/config.toml"
    config.parent.mkdir()
    config.write_text('[llm]\ninvalid = "TOKEN=synthetic-secret"')
    result = doctor.check_ollama(timeout=1)
    assert result.status == "FAIL"
    assert "synthetic-secret" not in repr(result)
    factory.assert_not_called()


def test_cli_table_exit_status_and_read_only_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    response_factory(monkeypatch, b'{"models": [{"name": "llama3.2"}]}')
    runner = CliRunner()
    result = runner.invoke(app, ["doctor", "--repo", str(tmp_path)])
    assert result.exit_code == 0, result.output
    for label in (
        "Python",
        "SQLite FTS5",
        "Database",
        "Bash hook",
        "Zsh hook",
        "Fish hook",
        "Powershell hook",
        "Ollama",
    ):
        assert label in result.output
    assert not (tmp_path / "data").exists()
    assert not (tmp_path / ".chronos").exists()
    monkeypatch.setattr(
        doctor, "check_fts5", lambda: Check("SQLite FTS5", "FAIL", "Unavailable")
    )
    result = runner.invoke(app, ["doctor", "--repo", str(tmp_path)])
    assert result.exit_code == 1
    assert runner.invoke(app, ["doctor", "--timeout", "0"]).exit_code != 0


def test_rendering_redacts_and_disables_markup() -> None:
    stream = io.StringIO()
    doctor.render_checks(
        [
            Check("Test", "WARN", "API_KEY=synthetic-secret"),
            Check("Markup", "WARN", "[link]literal[/link]"),
        ],
        Console(file=stream, width=100),
    )
    assert "synthetic-secret" not in stream.getvalue()
    assert "[REDACTED]" in stream.getvalue()
    assert "[link]literal[/link]" in stream.getvalue()

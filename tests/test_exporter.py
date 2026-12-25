from __future__ import annotations

import hashlib
import json
import stat
from pathlib import Path

import pytest
from typer.testing import CliRunner

from chronos.cli import app
from chronos.core.exporter import export_incident, incident_data, write_export
from chronos.storage.db import connect, initialize_database


@pytest.fixture
def incident(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    repo = tmp_path / "personal-project"
    repo.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    database = initialize_database(tmp_path / "db")
    monkeypatch.setenv("CHRONOS_DB_PATH", str(database))
    with connect(database) as db:
        for index in (1, 2):
            fingerprint = {
                "os": {"system": "Linux", "API_KEY": "legacy-private-os"},
                "versions": {
                    "python": "3.13",
                    "custom": "PASSWORD=legacy-private-version",
                },
                "env_keys": ["PATH", "NEW_VAR"] if index == 2 else ["PATH"],
                "package_managers": ["pip"],
                "lockfiles": {"uv.lock": str(index) * 64},
                "containers": {"web": f"nginx:{index}"},
            }
            db.execute(
                "INSERT INTO snapshots(id,timestamp,repo_path,git_branch,"
                "env_fingerprint_json) "
                "VALUES (?,?,?,?,?)",
                (
                    index,
                    f"2026-12-{20 + index}T12:00:00Z",
                    str(repo),
                    "main",
                    json.dumps(fingerprint),
                ),
            )
            db.execute(
                "INSERT INTO package_states VALUES (?,?,?,?)",
                (index, "pip", "pytest", str(index)),
            )
        db.executemany(
            "INSERT INTO shell_events(timestamp,cwd,command,exit_code) "
            "VALUES (?,?,?,?)",
            [
                ("2026-12-22T10:00:00Z", str(repo), f"python {repo}/check.py", 1),
                (
                    "2026-12-22T10:01:00Z",
                    str(repo),
                    "API_KEY=legacy-private-command pytest",
                    2,
                ),
                ("2026-12-22T10:02:00Z", str(repo), "echo successful-command", 0),
                ("2026-12-22T10:03:00Z", "", "pytest unknown-scope", 1),
                (
                    "2026-12-22T10:04:00Z",
                    str(tmp_path / "other"),
                    "another-repo-failure",
                    1,
                ),
                (
                    "2026-12-22T10:05:00Z",
                    str(repo),
                    "echo <script>x</script> ![image](https://example.invalid) "
                    "| `code` @someone",
                    1,
                ),
            ],
        )
    return database, repo


def test_markdown_summary_is_redacted_scoped_and_read_only(
    incident: tuple[Path, Path],
) -> None:
    database, repo = incident
    before = hashlib.sha256(database.read_bytes()).hexdigest()
    result = export_incident(1, 2, repo=repo, db_path=database)
    for text in (
        "# Chronos incident summary",
        "## Environment summary",
        "3.13",
        "Package drift",
        "uv.lock",
        "SHA-256",
        "nginx:1",
        "nginx:2",
        "Failed commands",
        "unknown",
        "NEW",
    ):
        assert text in result
    for private in (
        "legacy-private",
        str(repo),
        str(repo.parent),
        "successful-command",
        "another-repo-failure",
    ):
        assert private not in result
    assert "REDACTED" in result
    assert "<script>" not in result
    assert "![image]" not in result
    assert "@someone" not in result
    assert "&lt;script&gt;" in result
    assert "\\|" in result
    assert hashlib.sha256(database.read_bytes()).hexdigest() == before


def test_json_matches_markdown_evidence_and_keeps_schema_keys(
    incident: tuple[Path, Path],
) -> None:
    database, repo = incident
    data = incident_data(1, 2, db_path=database)
    encoded = export_incident(1, 2, db_path=database, format="json")
    assert json.loads(encoded) == data
    assert data["environment"]["env_keys_added"] == ["NEW_VAR"]
    assert data["environment"]["packages"][0]["after"] == "2"
    assert data["snapshots"][0]["runtimes"]["python"] == "3.13"
    assert all(item["exit_code"] for item in data["failed_commands"])
    assert len(data["failed_commands"]) == 4
    assert data["failed_commands"][0]["command"] == "python [repository]/check.py"
    assert "legacy-private" not in encoded
    assert str(repo) not in encoded


def test_cli_stdout_is_plain_markdown_and_json(incident: tuple[Path, Path]) -> None:
    runner = CliRunner()
    args = ["export", "--from", "1", "--to", "2"]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    assert result.output.startswith("# Chronos incident summary\n")
    assert "\x1b" not in result.output
    result = runner.invoke(app, [*args, "--format", "json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["format_version"] == 1
    assert runner.invoke(app, [*args, "--format", "html"]).exit_code != 0


def test_export_file_is_private_and_never_overwrites(
    incident: tuple[Path, Path], tmp_path: Path
) -> None:
    path = tmp_path / "incident.md"
    args = ["export", "--from", "1", "--to", "2", "--output", str(path)]
    runner = CliRunner()
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    before = path.read_bytes()
    assert before.startswith(b"# Chronos incident summary")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert runner.invoke(app, args).exit_code == 1
    assert path.read_bytes() == before
    link = tmp_path / "link"
    link.symlink_to(path)
    with pytest.raises(FileExistsError):
        write_export(link, "overwrite")
    assert path.read_bytes() == before


def test_empty_window_and_legacy_snapshots(incident: tuple[Path, Path]) -> None:
    database, _ = incident
    with connect(database) as db:
        db.execute("UPDATE snapshots SET env_fingerprint_json='{}'")
    result = export_incident(1, 1, db_path=database)
    assert "No recorded failed commands" in result
    assert "Docker comparison unavailable" in result
    assert "Lockfile comparison unavailable" in result


def test_export_errors_do_not_create_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "missing"
    monkeypatch.setenv("CHRONOS_DB_PATH", str(database))
    output = tmp_path / "incident.md"
    result = CliRunner().invoke(
        app, ["export", "--from", "1", "--to", "2", "--output", str(output)]
    )
    assert result.exit_code == 1
    assert not database.exists()
    assert not output.exists()


def test_runtime_control_sequences_cannot_hide_credential_markers(
    incident: tuple[Path, Path],
) -> None:
    database, _ = incident
    with connect(database) as db:
        db.execute(
            "UPDATE snapshots SET env_fingerprint_json=? WHERE id=2",
            (json.dumps({"versions": {"custom": "TO\x1b[31mKEN=hidden-private"}}),),
        )
    assert "hidden-private" not in export_incident(1, 2, db_path=database)


def test_sensitive_mapping_keys_cannot_masquerade_as_schema_fields(
    incident: tuple[Path, Path],
) -> None:
    database, _ = incident
    with connect(database) as db:
        db.execute(
            "UPDATE snapshots SET env_fingerprint_json=? WHERE id=2",
            (
                json.dumps(
                    {
                        "os": {
                            "env_keys_added": "private-under-schema-like-name",
                            "TO\x1b[31mKEN": "private-under-obscured-name",
                        }
                    }
                ),
            ),
        )
    output = export_incident(1, 2, db_path=database, format="json")
    assert "private-under" not in output
    assert "env_keys_added" in json.loads(output)["environment"]

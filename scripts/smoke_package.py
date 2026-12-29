"""Verify a built wheel from an isolated environment, with no LLM requests.

Run with uv run --isolated --no-project --with <built-wheel> python this_script.py.
"""

from __future__ import annotations

import json
import os
import shlex
import sqlite3
import subprocess
import sys
import time
from importlib.metadata import distribution
from pathlib import Path
from tempfile import TemporaryDirectory

import chronos
from chronos.storage.db import list_repositories


def main() -> None:
    package = distribution("chronos-agentic-cli")
    installed_module = Path(package.locate_file("chronos/__init__.py")).resolve()
    assert installed_module.is_file(), "Install the wheel, not an editable checkout"
    assert Path(chronos.__file__).resolve() == installed_module
    executable = Path(sys.executable).parent / "chronos"
    assert executable.is_file(), "The wheel must provide a console entry point"

    with TemporaryDirectory(prefix="chronos-package-") as directory:
        root = Path(directory).resolve()
        home, repo = root / "home", root / "repo"
        home.mkdir()
        repo.mkdir()
        database = home / ".chronos/chronos.db"
        env = {**os.environ, "HOME": str(home), "CHRONOS_DB_PATH": str(database)}

        def run(*args: str) -> str:
            return subprocess.run(
                list(args),
                cwd=repo,
                env=env,
                text=True,
                capture_output=True,
                check=True,
                timeout=90,
            ).stdout

        def git(*args: str) -> str:
            return run(
                "git",
                "-c",
                "user.name=Package Test",
                "-c",
                "user.email=package-test@example.invalid",
                "-c",
                "commit.gpgsign=false",
                *args,
            )

        help_text = run(str(executable), "--help")
        for command in (
            "init",
            "setup",
            "ingest",
            "snapshot",
            "watch",
            "diff",
            "ask",
            "hook",
            "tui",
            "git-hook",
            "doctor",
            "bisect",
            "export",
            "prune",
            "pin",
            "unpin",
            "pins",
            "repos",
            "mcp",
            "service",
        ):
            assert command in help_text
        preview = run(str(executable), "setup", "--shell", "bash", "--dry-run")
        assert "Dry run: no files changed." in preview
        assert not database.exists()
        assert not (home / ".bashrc").exists()
        assert "ChronosPromptRecorder" in run(str(executable), "hook", "powershell")
        initialization = run(str(executable), "init")
        assert "██████╗" in initialization or "CHRONOS" in initialization
        assert (home / ".chronos/config.toml").is_file()
        history = root / "history"
        history.write_text("pytest -q\nTOKEN=package-private-value echo redacted\n")
        ingest = (str(executable), "ingest", "--history-file", str(history))
        assert "2 new" in run(*ingest)
        assert "0 new" in run(*ingest)

        git("init", "--quiet")
        source = repo / "demo.py"
        for index in (1, 2):
            source.write_text(f"print({index})\n")
            git("add", "demo.py")
            git("commit", "--quiet", "-m", f"Revision {index}")
            assert f"snapshot {index}" in run(str(executable), "snapshot")
        assert "demo.py" in run(str(executable), "diff", "--from", "1", "--to", "2")
        run(str(executable), "pin", "1", "--label", "base")
        assert "base" in run(str(executable), "pins")
        overview = run(str(executable), "repos")
        assert "Tracked repositories" in overview and "Snapshots" in overview
        repositories = list_repositories(database)
        assert len(repositories) == 1
        assert repositories[0].snapshots == 2 and repositories[0].pins == 1
        assert repositories[0].disk_status == "present"
        before = database.read_bytes()
        messages = [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "package-smoke", "version": "1"},
                },
            },
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "chronos_list_pins", "arguments": {}},
            },
        ]
        mcp = subprocess.run(
            [str(executable), "mcp", "--repo", str(repo)],
            input="".join(json.dumps(message) + "\n" for message in messages),
            cwd=repo,
            env=env,
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        responses = [json.loads(line) for line in mcp.stdout.splitlines()]
        assert [response["id"] for response in responses] == [1, 2, 3]
        assert responses[0]["result"]["serverInfo"]["version"] == package.version
        assert len(responses[1]["result"]["tools"]) == 5
        for tool in responses[1]["result"]["tools"]:
            assert tool["annotations"] == {
                "readOnlyHint": True,
                "destructiveHint": False,
                "idempotentHint": True,
                "openWorldHint": False,
            }
        assert responses[2]["result"]["isError"] is False
        pin_data = json.loads(responses[2]["result"]["content"][0]["text"])
        assert pin_data["data"]["pins"][0]["label"] == "base"
        assert mcp.stderr == "" and database.read_bytes() == before
        preview = run(
            str(executable), "service", "install", "--repo", str(repo), "--dry-run"
        )
        assert "Would install" in preview
        assert "No watcher service installed" in run(
            str(executable), "service", "status"
        )
        assert "demo.py" in run(
            str(executable), "diff", "--from", "pin:base", "--to", "2"
        )
        report = run(str(executable), "export", "--from", "pin:base", "--to", "2")
        run(str(executable), "unpin", "base")
        assert "No pinned snapshots" in run(str(executable), "pins")
        assert report.startswith("# Chronos incident summary")
        assert "package-private-value" not in report
        test_command = shlex.join(
            [
                sys.executable,
                "-c",
                "from pathlib import Path; "
                "raise SystemExit(int('print(2)' in Path('demo.py').read_text()))",
            ]
        )
        bisection = subprocess.run(
            [
                str(executable),
                "bisect",
                "--good",
                "HEAD~1",
                "--bad",
                "HEAD",
                "--cmd",
                test_command,
            ],
            input="y\n",
            cwd=repo,
            env=env,
            text=True,
            capture_output=True,
            check=True,
            timeout=90,
        )
        assert "First bad commit" in bisection.stdout

        assert "chronos.collectors.hook_collector" in run(
            str(executable), "hook", "bash"
        )
        fish_hook = run(str(executable), "hook", "fish")
        assert "--on-event fish_preexec" in fish_hook
        assert "--on-event fish_postexec" in fish_hook
        assert "3 Git hooks" in run(str(executable), "git-hook", "install")
        assert "0 Git hooks" in run(str(executable), "git-hook", "install")
        # Health checks must remain useful with no model server or credentials.
        env["OLLAMA_API_BASE"] = "http://127.0.0.1:1"
        assert "Chronos doctor" in run(str(executable), "doctor")
        assert "3 Git hooks" in run(str(executable), "git-hook", "uninstall")
        event = "\0".join(
            [
                "package-smoke",
                "1700000000",
                "1700000001",
                str(repo),
                "3",
                "echo package-hook",
                "",
            ]
        )
        subprocess.run(
            [sys.executable, "-m", "chronos.collectors.hook_collector"],
            input=event,
            text=True,
            cwd=repo,
            env=env,
            check=True,
            timeout=30,
        )
        with sqlite3.connect(database) as db:
            assert db.execute("SELECT count(*) FROM snapshots").fetchone()[0] == 2
            assert db.execute("SELECT count(*) FROM hook_events").fetchone()[0] == 1
            assert "package-private-value" not in "\n".join(db.iterdump())
            assert (
                db.execute(
                    "SELECT count(*) FROM timeline_fts "
                    "WHERE timeline_fts MATCH 'pytest'"
                ).fetchone()[0]
                > 0
            )

        maintenance = run(str(executable), "prune", "--older-than", "365", "--vacuum")
        assert "Removed 1 shell events" in maintenance
        assert "VACUUM completed" in maintenance
        with sqlite3.connect(database) as db:
            assert db.execute("SELECT count(*) FROM hook_events").fetchone()[0] == 0
            assert db.execute("SELECT count(*) FROM snapshots").fetchone()[0] == 2
            assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert "0 new" in run(*ingest)

        # Exercise the installed CLI: baseline is idle, one Git drift reaches cap.
        watch_log = root / "watch.log"
        with watch_log.open("w") as output:
            process = subprocess.Popen(
                [str(executable), "watch", "--interval", "5", "--max-snapshots", "1"],
                cwd=repo,
                env=env,
                stdout=output,
                stderr=subprocess.STDOUT,
            )
            try:
                deadline = time.monotonic() + 30
                while "Baseline observed" not in watch_log.read_text():
                    assert process.poll() is None, watch_log.read_text()
                    assert time.monotonic() < deadline, "Watcher did not become ready"
                    time.sleep(0.05)
                with sqlite3.connect(database) as db:
                    assert (
                        db.execute("SELECT count(*) FROM snapshots").fetchone()[0] == 2
                    )
                (repo / "watch-change.txt").write_text("new untracked file\n")
                assert process.wait(timeout=90) == 0, watch_log.read_text()
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=10)
        assert "1 snapshots recorded" in watch_log.read_text()
        with sqlite3.connect(database) as db:
            assert db.execute("SELECT count(*) FROM snapshots").fetchone()[0] == 3

    print(
        f"Installed chronos-agentic-cli {package.version}: package smoke test passed."
    )


if __name__ == "__main__":
    main()

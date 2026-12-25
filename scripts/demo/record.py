"""Record an explicitly staged, reproducible Chronos demo using asciinema + agg."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
QUESTION = "Why did pytest start failing since yesterday?"


def run(args: list[str], cwd: Path, **kwargs: Any) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args, cwd=cwd, text=True, capture_output=True, timeout=180, **kwargs
    )


def prepare(directory: Path) -> dict[str, str]:
    from typer.testing import CliRunner

    from chronos.agent import archaeologist
    from chronos.cli import app
    from chronos.storage.db import connect, initialize_database

    repo = directory / "checkout"
    repo.mkdir()
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_DATE": "2026-12-24T10:00:00Z",
        "GIT_COMMITTER_DATE": "2026-12-24T10:00:00Z",
    }

    def git(*args: str) -> str:
        return run(
            [
                "git",
                "-c",
                "user.name=Demo",
                "-c",
                "user.email=demo@example.invalid",
                "-c",
                "commit.gpgsign=false",
                *args,
            ],
            repo,
            env=env,
            check=True,
        ).stdout.strip()

    git("init", "-b", "main")
    (repo / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n")
    (repo / "test_client.py").write_text(
        "import httpx\n\ndef test_client():\n"
        "    with httpx.Client(app=lambda scope: None):\n        pass\n"
    )
    python = directory / "venv/bin/python"
    run(["uv", "venv", str(python.parent.parent)], repo, check=True)
    commits = []
    for version in ("0.27.2", "0.28.1"):
        (repo / "requirements.txt").write_text(f"httpx=={version}\n")
        git("add", ".")
        git("commit", "-m", f"Pin httpx {version}")
        commits.append(git("rev-parse", "HEAD"))
        run(
            [
                "uv",
                "pip",
                "install",
                "--python",
                str(python),
                "pytest==8.3.5",
                f"httpx=={version}",
            ],
            repo,
            check=True,
        )
        observed = run(
            [str(python), "-c", "import httpx; print(httpx.__version__)"],
            repo,
            check=True,
        ).stdout.strip()
        assert observed == version
        result = run(
            [str(python), "-m", "pytest", "-q", "--tb=short", "--color=yes"],
            repo,
            env={**env, "COLUMNS": "88", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
        )
        assert result.returncode == (0 if version == "0.27.2" else 1), result.stdout
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = "2026-12-25T09:00:00Z"
    assert "unexpected keyword argument 'app'" in result.stdout
    assert git("diff", "--name-only", "HEAD~1", "HEAD") == "requirements.txt"
    database = initialize_database(directory / "chronos.db")
    with connect(database) as db:
        for index, (sha, version) in enumerate(zip(commits, ("0.27.2", "0.28.1")), 1):
            stamp = f"2026-12-{23 + index}T10:00:00Z"
            db.execute(
                "INSERT INTO snapshots(id,timestamp,repo_path,git_commit,"
                "env_fingerprint_json) VALUES (?,?,?,?,?)",
                (
                    index,
                    stamp,
                    str(repo),
                    sha,
                    json.dumps({"package_managers": ["pip"], "env_keys": []}),
                ),
            )
            db.execute(
                "INSERT INTO package_states VALUES (?,?,?,?)",
                (index, "pip", "httpx", version),
            )
            db.execute(
                "INSERT INTO shell_events(timestamp,cwd,command,exit_code) "
                "VALUES (?,?,?,?)",
                (stamp, str(repo), "pytest -q", index - 1),
            )

    def completion(**kwargs: Any) -> dict[str, Any]:
        results = {
            message["tool_call_id"]: json.loads(message["content"])
            for message in kwargs["messages"]
            if message["role"] == "tool"
        }
        if not results:
            calls = [
                ("drift", "get_timeline_diff", {"time_a": "1", "time_b": "2"}),
                ("commit", "inspect_git_commit", {"sha": commits[1]}),
            ]
            message = {
                "tool_calls": [
                    {
                        "id": identifier,
                        "type": "function",
                        "function": {"name": name, "arguments": json.dumps(arguments)},
                    }
                    for identifier, name, arguments in calls
                ]
            }
        else:
            drift = results["drift"]["data"]
            assert "0.27.2" in json.dumps(drift) and "0.28.1" in json.dumps(drift)
            commit = results["commit"]["data"]
            assert commit["sha"] == commits[1]
            assert "requirements.txt" in commit["stat"]
            report = {
                "root_cause": "httpx 0.27.2 -> 0.28.1 removed Client(app=...).",
                "confidence_score": 1.0,
                "evidence_timeline": [
                    {
                        "tool_call_id": "drift",
                        "description": (
                            "pip: httpx 0.27.2 -> 0.28.1 between recorded snapshots."
                        ),
                    },
                    {
                        "tool_call_id": "commit",
                        "description": (
                            f"Commit {commits[1][:7]}: Pin httpx 0.28.1; "
                            "requirements.txt (+1/-1)."
                        ),
                    },
                ],
                "suggested_fix_command": "uv pip install httpx==0.27.2",
            }
            message = {"content": json.dumps(report)}
        return {"choices": [{"message": message}]}

    with (
        patch.dict(
            os.environ,
            {
                "CHRONOS_DB_PATH": str(database),
                "HOME": str(directory),
                "CHRONOS_MODEL": "demo/scripted",
                "COLUMNS": "88",
                "TERM": "xterm-256color",
            },
        ),
        patch.object(archaeologist, "completion", completion),
    ):
        answer = CliRunner().invoke(
            app, ["ask", QUESTION, "--repo", str(repo)], color=True
        )
    assert answer.exit_code == 0, (answer.output, answer.exception)
    assert commits[1][:7] in answer.output
    diff = git("diff", "HEAD~1", "HEAD", "--", "requirements.txt")
    # Keep the real patch hunk; omit redundant Git path headers in the replay.
    hunk = diff[diff.index("@@") :]
    return {"pytest": result.stdout, "answer": answer.output, "diff": hunk}


def playback(payload: Path) -> None:
    data = json.loads(payload.read_text())
    start = time.monotonic()

    def at(second: float, text: str) -> None:
        time.sleep(max(0, start + second - time.monotonic()))
        print(text, end="", flush=True)

    header = "\033[1;36mCHRONOS / dependency regression\033[0m\r\n"
    label = (
        "\033[2mStaged demo | real tools + scripted LLM | edited timing\033[0m\r\n\r\n"
    )
    at(0, "\033[2J\033[H\033[?25l" + header + label)
    at(0.5, "\033[1;32m$ \033[0mpytest -q\r\n")
    at(1.2, data["pytest"])
    at(4, "\033[2J\033[H" + header + label)
    command = f'chronos ask "{QUESTION}"'
    at(4.1, "\033[1;32m$ \033[0m")
    for index, char in enumerate(command):
        at(4.1 + index * 0.012, char)
    submitted = 5.0
    first, rest = data["answer"].split("\n", 1)
    at(submitted, "\r\n" + first + "\r\n")
    at(submitted + 3, rest)
    at(10, "\r\n\033[1;32m$ \033[0mgit diff HEAD~1 HEAD -- requirements.txt\r\n")
    for line in data["diff"].splitlines():
        color = "31" if line.startswith("-") else "32" if line.startswith("+") else "36"
        at(10, f"\033[{color}m{line}\033[0m\r\n")
    at(15, "\033[?25h")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--playback", type=Path)
    parser.add_argument("--agg", default="agg")
    args = parser.parse_args()
    if args.playback:
        playback(args.playback)
        return
    with tempfile.TemporaryDirectory(prefix="chronos-demo-") as temp:
        directory = Path(temp)
        payload = directory / "replay.json"
        payload.write_text(json.dumps(prepare(directory)))
        target = ROOT / "docs/assets/chronos-demo.cast"
        command = shlex.join(
            [sys.executable, str(Path(__file__).resolve()), "--playback", str(payload)]
        )
        subprocess.run(
            [
                "asciinema",
                "rec",
                "--overwrite",
                "--cols",
                "88",
                "--rows",
                "25",
                "--env",
                "TERM",
                "--title",
                "Chronos staged dependency regression",
                "--command",
                command,
                str(target),
            ],
            check=True,
        )
        # Remove recording-machine metadata; snap the final cursor event to 15s.
        events = [json.loads(line) for line in target.read_text().splitlines()]
        events[0] = {
            "version": 2,
            "width": 88,
            "height": 25,
            "title": "Staged demo: real tools, scripted LLM, edited timing",
            "env": {"TERM": "xterm-256color"},
        }
        offset = events[1][0]
        for event in events[1:]:
            event[0] = min(15.0, round(event[0] - offset, 3))
        events[-1][0] = 15.0
        target.write_text("\n".join(json.dumps(event) for event in events) + "\n")
        # agg repeats the terminal's final event interval. Render through the
        # patch at 10s, then explicitly hold it for 5s (no duplicate cursor frame).
        render_cast = directory / "render.cast"
        render_cast.write_text(
            "\n".join(json.dumps(event) for event in events[:-1]) + "\n"
        )
        subprocess.run(
            [
                args.agg,
                "--renderer",
                "resvg",
                "--font-family",
                "DejaVu Sans Mono",
                "--font-size",
                "16",
                "--last-frame-duration",
                "5",
                str(render_cast),
                str(target.with_suffix(".gif")),
            ],
            check=True,
        )
        print("Created 15-second GIF and asciinema recording in docs/assets/.")


if __name__ == "__main__":
    main()

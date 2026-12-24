# AGENTS.md — chronos-cli (Local Time-Travel Git & Shell Archaeologist)

## Project Overview
`chronos-cli` is an open-source, local-first AI CLI & TUI tool that indexes shell history, Git commits, and system environment snapshots (packages, env vars, ports) into SQLite, allowing developers to query regressions and environment drift in natural language.

## Tech Stack & Tooling
- **Language:** Python 3.11+
- **Package Manager:** `uv` (use `uv run`, `uv add`, `uv sync`)
- **CLI & TUI Framework:** `Typer` (CLI commands), `Rich` (formatted tables/diffs), `Textual` (interactive timeline TUI)
- **Database & Search:** `SQLite` (built-in `sqlite3` with FTS5 full-text search enabled)
- **Git & System Inspection:** `GitPython` (or subprocess `git`), `psutil`
- **AI / LLM Layer:** `LiteLLM` + `Pydantic` (structured outputs; default to local `ollama/llama3.2` with fallback to `OPENAI_API_KEY` / `ANTHROPIC_API_KEY`)
- **Testing & Linting:** `pytest`, `ruff`

## Build, Run & Test Commands
- Install dependencies: `uv sync`
- Run CLI locally: `uv run chronos --help`
- Run all tests: `uv run pytest -q`
- Run single test file: `uv run pytest tests/test_collector.py`
- Lint & format check: `uv run ruff check . && uv run ruff format --check .`

## Architecture & Module Boundaries
- `src/chronos/cli.py`: Typer entrypoint (`init`, `snapshot`, `ingest`, `ask`, `tui`, `doctor`). Keep thin; delegate logic to core modules.
- `src/chronos/storage/`: SQLite schema, migrations, FTS5 indexing, and query helpers.
- `src/chronos/collectors/`: Modular collectors for `git_collector.py`, `shell_collector.py` (zsh/bash/fish), and `env_collector.py` (pip/npm/uv versions, OS info, active ports).
- `src/chronos/agent/`: LLM tool-calling orchestrator, context retriever, and natural-language-to-SQL/Git-bisect planner.
- `src/chronos/tui/`: Textual app for visual timeline scrubbing and diff inspection.
- `tests/`: Pytest suite using temporary SQLite DBs and fixture git repositories.

## Coding Conventions & Guardrails
- **Type Hints:** Strict type annotations (`from __future__ import annotations`) on all functions and Pydantic models.
- **Privacy & Security First:** NEVER store raw secret values from `.env` files or shell commands. Automatically redact keys matching `KEY`, `TOKEN`, `SECRET`, `PASSWORD`, `AUTH`, or `CREDENTIAL` before writing to SQLite.
- **Non-Destructive Execution:** Agent-suggested `git bisect` or diagnostic shell commands must run in read-only mode or prompt for explicit user confirmation before modifying working tree state.
- **Verification Gate:** Before finishing any phase or task, run `uv run ruff check .` and `uv run pytest -q` and fix all errors.

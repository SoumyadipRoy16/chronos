# Contributing to Chronos

Thanks for helping make development history easier to investigate.

## Set up a checkout

Use Python 3.11+, Git, and uv. Install Bash 5+, Zsh, and Fish 3.7+ to exercise both live-hook
integrations; on macOS, put the modern Bash executable on PATH.

```sh
git clone https://github.com/SoumyadipRoy16/chronos.git
cd chronos
uv sync --locked
uv run chronos --help
```

Read [AGENTS.md](AGENTS.md) for module boundaries and project conventions.

## Make a change

- Keep CLI commands thin and put behavior in the corresponding core module.
- Redact secrets before database, FTS, or model-context writes. Use synthetic
  credentials in tests, never personal shell history or real tokens.
- Keep investigation tools read-only. Commands that change state need explicit
  user confirmation; the TUI must never execute a suggested fix.
- Add regression coverage for behavior changes. Use temporary repositories and
  databases, mocked LLM responses, and Textual's headless pilot.
- Update the README when changing commands, configuration, or privacy boundaries.

## Verify before opening a pull request

```sh
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
uv build --no-sources
uv run --no-project --with ./dist/*.whl python scripts/smoke_package.py
```

Tests require no API keys or running model server. Zsh/Fish tests skip if their shell is
unavailable; CI installs all three supported shells. GitHub Actions checks Linux and
macOS on Python 3.11–3.14.

Describe the problem, resulting behavior, and verification in your pull request.
Keep each change focused. Do not commit local databases, environment files,
virtual environments, generated distributions, or private transcripts.

## Report an issue

Use the [issue templates](https://github.com/SoumyadipRoy16/chronos/issues/new/choose)
for reproducible bugs or focused feature proposals. Include the command, platform,
Python version, and expected/actual behavior. Sanitize logs and examples before
posting: shell history, paths, repository names, and prompts can be sensitive.

Contributions are provided under the repository's [MIT license](LICENSE).

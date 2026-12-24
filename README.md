<div align="center">

**Your development history, ready to investigate.**

<div align="center">
<code><em>&nbsp;██████╗██╗&nbsp;&nbsp;██╗██████╗&nbsp;&nbsp;██████╗&nbsp;███╗&nbsp;&nbsp;&nbsp;██╗&nbsp;██████╗&nbsp;███████╗<br>
██╔════╝██║&nbsp;&nbsp;██║██╔══██╗██╔═══██╗████╗&nbsp;&nbsp;██║██╔═══██╗██╔════╝<br>
██║&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;███████║██████╔╝██║&nbsp;&nbsp;&nbsp;██║██╔██╗&nbsp;██║██║&nbsp;&nbsp;&nbsp;██║███████╗<br>
██║&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;██╔══██║██╔══██╗██║&nbsp;&nbsp;&nbsp;██║██║╚██╗██║██║&nbsp;&nbsp;&nbsp;██║╚════██║<br>
╚██████╗██║&nbsp;&nbsp;██║██║&nbsp;&nbsp;██║╚██████╔╝██║&nbsp;╚████║╚██████╔╝███████║<br>
&nbsp;╚═════╝╚═╝&nbsp;&nbsp;╚═╝╚═╝&nbsp;&nbsp;╚═╝&nbsp;╚═════╝&nbsp;╚═╝&nbsp;&nbsp;╚═══╝&nbsp;╚═════╝&nbsp;╚══════╝</em></code>
</div>

<p align="center"><code>$ chronos ask "What changed?"</code></p>

[![CI](https://github.com/SoumyadipRoy16/chronos/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/SoumyadipRoy16/chronos/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](#requirements)
[![License: MIT](https://img.shields.io/badge/license-MIT-22c55e)](LICENSE)
[![Local first](https://img.shields.io/badge/local--first-SQLite-0891b2?logo=sqlite&logoColor=white)](#privacy-and-execution-boundaries)

[Quickstart](#quickstart) · [Installation](#installation) · [Commands](#commands) · [Architecture](#architecture) · [Contributing](CONTRIBUTING.md)

</div>

Chronos is a local-first CLI and terminal UI for investigating development
regressions. It records shell activity, Git state, and environment snapshots in
SQLite so you can compare recorded states or ask an AI investigator what changed.

| Record | Compare | Investigate |
| :--- | :--- | :--- |
| Import Bash, Zsh, and Fish history; capture live Bash/Zsh activity | See code changes, failed commands, and package/environment drift | Ask questions with local Ollama or browse an interactive Textual timeline |

**Local by default.** Collection, diffs, and the timeline work without an LLM.
AI uses Ollama by default; cloud providers require explicit selection or opt-in
fallback. Secret patterns are redacted before storage. See the
[privacy details](#privacy-and-execution-boundaries) for the boundaries.

> **Early release · v0.1.0** — Install from this repository. Historical comparisons
> need recorded snapshots; Chronos cannot recover state from before collection began.

## Explore the guide

[Shell hooks](#live-shell-hooks) · [Interactive TUI](#interactive-timeline) ·
[Development](#development-and-verification) · [Packaging](#packaging) ·
[Troubleshooting](#troubleshooting)

## Requirements

- Python **3.11+**, Git, and SQLite with **FTS5** support.
- Linux or macOS. Live hooks require **Bash 5+** or **Zsh**.
- Ollama and a tool-capable model for local AI investigations. Collection,
  comparisons, and timeline browsing work without a model server.
- Node/npm, Rust, and uv are optional snapshot inputs; missing tools are recorded
  as unavailable. Python packages describe the interpreter running Chronos.

## Installation

Clone the repository first:

```sh
git clone https://github.com/SoumyadipRoy16/chronos.git
cd chronos
```

From the repository root, install this checkout as an isolated command-line tool
with either uv or pipx:

```sh
uv tool install --python 3.11 .
```

```sh
# Use a Python 3.11+ interpreter for pipx's tool environment.
pipx install --python python3.11 .
```

Ensure the tool executable directory is on your PATH (`uv tool update-shell` or
`pipx ensurepath` can configure it), then open a new shell and run `chronos --help`.

For development, install the locked dependencies and run from the checkout:

```sh
uv sync --locked
uv run chronos --help
```

The examples below use the installed `chronos` executable. From a development
checkout, replace `chronos` with `uv run chronos`.

## Quickstart

Run these inside a Git repository:

```sh
chronos init
chronos ingest --shell bash       # Or --shell zsh / --shell fish
chronos snapshot --repo .

# Make your usual code or dependency changes, then capture another state.
chronos snapshot --repo .
chronos diff --from 1 --to 2
chronos tui --repo .
```

Use the snapshot IDs printed by `snapshot`; IDs `1` and `2` illustrate a new
database. Historical comparisons require snapshots to have been collected.

For AI investigation, start Ollama, make the default model available, and ask:

```sh
ollama pull llama3.2
chronos ask "What changed between snapshots 1 and 2?" --repo .
```

## Commands

| Command | Purpose |
| --- | --- |
| `chronos init` | Create or upgrade the database and create default config |
| `chronos ingest --shell bash` | Import unseen history records |
| `chronos snapshot --repo .` | Capture Git and environment state |
| `chronos diff --from 1 --to 2` | Compare recorded states with a Rich summary |
| `chronos ask "question"` | Investigate using read-only tools and an LLM |
| `chronos hook bash` | Print a Bash hook; use `zsh` for Zsh |
| `chronos tui --repo .` | Browse the interactive timeline |

Every command supports `--help`.

## Architecture

```mermaid
flowchart LR
    History[Shell history] --> Collectors[Collectors]
    Git[Git repository] --> Collectors
    Environment[Packages, runtimes, ports] --> Collectors
    Hooks[Bash / Zsh hooks] --> Worker[Background recorder]
    Collectors --> Redaction[Secret redaction]
    Worker --> Redaction
    Redaction --> DB[(SQLite + FTS5)]
    DB --> Diff[Read-only diff engine]
    Git --> Diff
    DB --> Tools[Read-only investigation tools]
    Diff --> Tools
    Tools <--> Agent[LiteLLM agent]
    Agent <--> Ollama[Local Ollama default]
    Agent -. explicit opt-in .-> Cloud[Cloud provider]
    Diff --> CLI[Rich CLI]
    Diff --> TUI[Textual timeline]
    DB --> TUI
    Agent --> CLI
    Agent --> TUI
```

| Module | Responsibility |
| --- | --- |
| `src/chronos/cli.py` | Thin Typer entry points |
| `src/chronos/storage/` | Schema, migrations, transactions, and FTS5 search |
| `src/chronos/collectors/` | History, hooks, Git, and environment collection |
| `src/chronos/security/` | Conservative secret redaction |
| `src/chronos/core/` | Initialization, snapshots, timeline diffs, and hook generation |
| `src/chronos/agent/` | Validated tools, bounded model loop, reports, and fix confirmation |
| `src/chronos/tui/` | Read-only timeline, inspectors, and background AI workers |

## Privacy and execution boundaries

Credential markers (`KEY`, `TOKEN`, `SECRET`, `PASSWORD`, `AUTH`, `CREDENTIAL`),
common token formats, credential URLs, and credential flags cause the entire
command or text field to be replaced with `[REDACTED]`. This intentionally favors
privacy over retaining useful fragments and can mask innocent matching words.
Structured values under sensitive keys are also masked. Environment values and
`.env` files are never collected. Redaction happens before database or FTS writes.
Unlabeled or encoded secrets cannot universally be identified by pattern matching;
review the history you choose to import.

The built-in collectors redact before persistence, and the agent redacts
questions and retrieved evidence before model requests. No model request is made
by initialization, collection, or diff commands. AI questions, transcripts, and
reports are not persisted. A cloud request requires an explicitly selected cloud
model or enabled fallback; `--no-allow-cloud-fallback` overrides an enabled setting.

SQLite files are local and unencrypted. Commit messages, filenames, and commands
can still contain private information that does not match a redaction pattern;
protect the database and its backups accordingly.

Investigations expose only read-only tools. CLI fixes require both
`--execute-fix` and confirmation of the exact command. The TUI never executes
suggested fixes. The agent does not automatically modify a working tree or run
`git bisect`.

## Storage and collection behavior

The database defaults to `~/.chronos/chronos.db`. Set `CHRONOS_DB_PATH` to
override its location. Configuration is created at `~/.chronos/config.toml`;
existing configuration and database records are preserved on repeated initialization.
The default model setting is `ollama/llama3.2` for AI investigations.

Snapshots capture Git HEAD, branch, dirty status, recent commit messages,
Python/Node/Rust/uv versions, Python packages in the running interpreter, local
npm dependencies, OS details, environment variable names, and listening TCP ports.
Missing tools and unavailable port permissions are recorded in the fingerprint.
Git inspection disables optional locks and filesystem monitors; collection does
not execute history, install packages, run npm scripts, or change the working tree.
Package additions, removals, and version changes are indexed for keyword lookup.

History ingestion supports Bash timestamp blocks, Zsh extended history and
continuations, and Fish command records. Each import atomically commits events,
FTS entries, deduplication records, and a byte-offset/content-digest checkpoint.
Unchanged histories are skipped; changed histories are reconciled using sanitized
record hashes and occurrence counts. This preserves repeated commands in a file
and avoids re-importing retained records after truncation or rotation. Changed
files are rescanned, so ingestion takes time proportional to file size. Identical
untimestamped commands after a rotation cannot reliably be distinguished from
previous occurrences. Incomplete records wait until the next import. Historical
cwd and exit codes are unknown; missing timestamps use the history file's mtime.

`chronos.storage.db` provides versioned schema initialization, transactional
connections with foreign-key enforcement, and parameterized FTS5 searches.
Schema version 3 includes ingestion checkpoints, commit records, and hook-event
deduplication. Initialization upgrades earlier schemas while preserving records. Collectors populate the standalone `timeline_fts` index in the same
transaction as their source records; direct SQL edits do not update it automatically.

## Time-travel comparisons

```sh
chronos diff --from "yesterday" --to "now"
chronos diff --from snapshot:1 --to snapshot:2
chronos diff --from 1 --to 2
chronos diff --from commit:abc1234 --to commit:def5678 --repo /path/to/repo
chronos diff --from "2026-12-22T10:00:00Z" --to "24 hours ago"
```

References accept snapshot IDs, recorded commit hashes (at least seven hex
characters), ISO-8601 dates/timestamps, `now`, `today`, `yesterday`, and
`N minutes/hours/days ago`. Bare numbers are snapshot IDs; use `commit:` for
all-numeric hashes. Naive dates/timestamps use UTC. Today and yesterday mean
midnight UTC, while relative durations are measured from one shared current time.

Time references select the latest snapshot at or before that time. Hashes select
the latest snapshot recording that exact commit; ambiguous hash prefixes are
rejected. Commits without a recorded snapshot cannot supply historical environment
evidence and are rejected. Use explicit snapshot IDs to compare different
snapshots of the same commit. With multiple recorded repositories, select a root
using `--repo`, or use a snapshot ID for `--from` to establish the repository.
Comparisons never mix repositories or silently reverse a backwards time range.

The Rich report shows the requested window and selected snapshot timestamps
side by side, committed `git diff --stat`, commits reachable from the end but not
the start, package additions/removals/version changes, runtime version changes,
and environment key additions/removals. The underlying
`chronos.core.differ.compare_timeline` returns a serializable Pydantic
`TimelineDiff` model. Environment value changes and historical uncommitted file
contents cannot be recovered from the collected metadata.

Shell evidence uses the requested **(start, end]** window. Known working
directories must belong to the selected repository; history records with unknown
cwd are included with an attribution note. Nonzero exit codes are marked
**FAILED** in red; missing exit codes remain unknown. No history commands execute.

Diffs open SQLite read-only and run Git with optional locks, external diffs, and
text conversion disabled. Missing Git objects still allow shell/environment
comparison. Unavailable package-manager data is marked unknown, rather than
reported as package removals. New snapshots record which managers were observed;
legacy optional-manager snapshots without that evidence are handled conservatively.

## AI investigations

Start Ollama locally with `llama3.2` available, collect snapshots and history, then:

```sh
chronos ask "Why did pytest start failing since yesterday?"
chronos ask "What changed between snapshots 1 and 2?" --repo /path/to/repo
chronos ask "Explain the regression" --model ollama/llama3.2 --max-steps 8
chronos ask "Suggest a fix" --execute-fix
```

The agent uses LiteLLM and defaults to the configured `ollama/llama3.2` model at
`http://localhost:11434`. Internally it uses the `ollama_chat/` route for native
multi-turn tool calls; see [LiteLLM's Ollama documentation](https://github.com/BerriAI/litellm-docs/blob/main/docs/providers/ollama.md).
No LLM is contacted by `init`, collectors, or `diff`.

The four available investigation tools search shell history with FTS5, retrieve
a timeline diff, inspect a Git commit, and find the last recorded successful
command using a glob pattern. They are repository-scoped, read-only, and validate
all arguments. Unknown cwd is marked as unscoped evidence, and unknown exit codes
are never treated as success. Multiple recorded repositories require `--repo`.
History and commit text are treated as untrusted evidence, not instructions.

The final Pydantic `InvestigationReport` includes a root-cause hypothesis, an
evidence timeline referencing successful tool-call IDs, a confidence score from
0 to 1, and an optional suggested fix. The report renders as Rich Markdown.
Citations establish which tool was used; they do not mechanically prove the
model's causal interpretation. Insufficient evidence requires zero confidence
and no suggested fix. No question, model transcript, or report is persisted.

`--execute-fix` displays the exact executable arguments and working directory,
then asks for confirmation with **No** as the default. Declining or reaching EOF
never executes the command. Execution uses an argument list with `shell=False`;
pipelines, redirection, variable expansion, compound commands, redacted commands,
and control characters are rejected. The command may change files only after
confirmation. A confirmed command's nonzero exit status is returned by the CLI.

Configure `~/.chronos/config.toml`:

```toml
[llm]
model = "ollama/llama3.2"
api_base = "http://localhost:11434"
allow_cloud_fallback = false
max_steps = 8
timeout = 60
# Optional overrides for fallback models:
openai_fallback_model = "openai/gpt-4o-mini"
anthropic_fallback_model = "anthropic/claude-sonnet-4-5"
```

`--model` overrides `CHRONOS_MODEL`, which overrides the configuration file.
`OLLAMA_API_BASE` overrides the local endpoint. To deliberately use a cloud model,
select it with `--model`, or enable `--allow-cloud-fallback` (or its config setting)
so a failed local request can fall back using `OPENAI_API_KEY`, then
`ANTHROPIC_API_KEY`. The selected provider is displayed before requesting it.
Credentials remain in the environment; questions and collected evidence are
redacted before transmission. Cloud fallback is disabled by default, even when
provider credentials are present. Model availability depends on the provider;
the fallback model identifiers can be overridden in config.

Investigations allow 8 model steps by default (configurable from 1 to 20), at most
8 tool calls per response and 24 total, a 60-second timeout per model request,
and bounded tool output. Truncation is explicitly marked. Invalid calls receive
safe error messages, malformed reports can be retried within the step budget,
and fabricated tool-call references are rejected. A failed investigation never
executes a fix. Agent tests mock every model request and need no Ollama server
or cloud credentials.

## Live shell hooks

Enable a hook in your current interactive shell:

```sh
# Bash 5 or newer:
eval "$(chronos hook bash)"

# Zsh:
eval "$(chronos hook zsh)"
```

For startup-file integration with an installed `chronos` executable, add
`eval "$(chronos hook bash)"` to `.bashrc`, or
`eval "$(chronos hook zsh)"` to `.zshrc`. Chronos only prints the hook; it never
edits these files. The generated hook uses the interpreter that generated it,
so regenerate it if that environment is moved or removed. Bash 3/4 are not
supported by the live hook; their saved histories can still be imported.

Hooks capture the start time, starting cwd, final exit code and approximate
wall-clock duration of each interactive command entry. Logging runs in a
disowned background process. Raw commands travel over an anonymous stdin pipe,
not command-line arguments or temporary files, and are redacted before both
SQLite and FTS writes. Event identities make retries idempotent. The prompt and
its exit status remain usable while the worker runs. Hook installation is
idempotent and preserves existing prompt callbacks. Bash skips installation if
an existing DEBUG trap owns command tracking, instead of replacing that trap.

Successful recognized commands trigger the same snapshot collector used by
`chronos snapshot`: `git commit` (including `git -C DIR commit`), `pip/pip3 install`,
`python/python3 -m pip install`, `uv pip install`, `uv add`, `uv sync`, and
`npm install/i/ci`. Shell aliases, arbitrary wrappers and compound command syntax
are not evaluated to discover triggers. The captured status belongs to the whole
interactive entry. Missing repositories or failed snapshots do not discard the
shell event. Recording is best effort; abrupt shell/process termination and
oversized entries (over 1 MiB) may lose an event. Hook records and bulk history
imports are separate streams and can overlap.

Schema version 3 adds hook-event deduplication while retaining earlier records.
No hook reads `.env` files or runs the captured command a second time.

## Interactive timeline

```sh
chronos tui
chronos tui --repo /path/to/repo
```

The left pane lists snapshots, deduplicated observed commits, and failed shell
commands in chronological order, initially selecting the latest entry. Use
**Up/Down**, **Home/End**, or the mouse to select an entry; **R** refreshes after
new background events arrive. The view displays the latest 500 entries.
Git entries use their first snapshot observation time, not the original commit
time. Unknown-cwd failures remain unattributed.

The right pane contains:

- **Diffs**: adjacent snapshots from the same repository, individual commit
  details, or failure details and the preceding recorded snapshot.
- **Env Drift**: recorded packages, runtimes and environment key names, with
  available changes from the previous snapshot. No environment values are shown.
- **Ask AI**: press **A** to focus the question input. Each question starts a
  read-only investigation scoped to the entry selected when submitted. Answers
  accumulate in an in-memory chat log. The configured model/provider is shown
  before requests, and the same cloud-fallback preferences apply as `chronos ask`.
  Suggested fixes are displayed only; the TUI has no fix-execution action.

Database loading, Git inspection and model calls run in Textual workers, keeping
the interface responsive. Old inspector results cannot replace a newer selection.
Closing the app cancels further investigation steps; an in-flight model request
may finish within its existing timeout. **Q** quits when the timeline is focused.
The TUI reads storage without creating or migrating a database, and displays
recoverable empty/error states. Run `chronos init` if an older schema needs updating.

TUI tests use Textual's headless `run_test()` pilot for mounting, keyboard and
tab navigation, refresh, background AI work, and error recovery. Agent requests
are mocked. Hook tests run real interactive Bash and Zsh processes; Zsh tests skip
when it is unavailable. `CHRONOS_TEST_ZSH` can point at a local Zsh binary, with
`CHRONOS_TEST_ZSH_MODULES` selecting its module directory when needed.

## Development and verification

```sh
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
```

Tests use temporary databases and Git repositories, mocked model responses, and
Textual's headless pilot. They do not need cloud credentials or an Ollama server.
Real hook tests require Bash 5+ and Zsh; install modern Bash on macOS and put it
on PATH before running the suite. Zsh tests skip when Zsh is unavailable.

[GitHub Actions CI](.github/workflows/ci.yml) runs on Linux and macOS with Python
3.11, 3.12, 3.13, and 3.14. Each job installs the locked dependencies, checks Ruff
and formatting, runs the tests, builds distributions, and smoke-tests the wheel
in a separate environment. CI installs the required shells and needs no API keys.

## Packaging

Build a source distribution and wheel:

```sh
uv build --no-sources
uv run --no-project --with ./dist/*.whl python scripts/smoke_package.py
```

The smoke test runs outside the checkout against the installed console script:
it initializes a temporary database, imports history twice, creates Git snapshots,
compares them, and exercises the packaged background hook receiver. It checks
FTS indexing and secret redaction without any model requests.

The source distribution includes source, tests, smoke tooling, lockfile, README,
and license. The wheel contains the runtime package and metadata. Local agent
skills, working databases, virtual environments, and Git metadata are excluded.
Nothing is published by the build or CI workflow.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| `chronos` is not found | Ensure the uv/pipx executable directory is on PATH, or use `uv run chronos` from the checkout |
| SQLite reports missing FTS5 | Use a Python distribution whose SQLite build includes FTS5 |
| Diff has no earlier snapshot | Capture two states first; historical state cannot be reconstructed after the fact |
| Multiple repositories are recorded | Supply `--repo /path/to/repository` |
| LLM request fails | Verify Ollama is running, the model is installed, and `[llm]` settings match the provider |
| Bash hook is skipped | Use Bash 5+ and check whether another integration already owns the DEBUG trap |
| TUI shows an older schema error | Run `chronos init` to apply the current schema |
| No failed commands appear after history import | Saved history lacks exit codes; enable a live hook to capture them |

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for setup, checks, and pull request guidance.

Keep CLI entry points thin, redact data before SQLite/FTS writes, and preserve
read-only investigation tools. Add regression tests for changed behavior and run
the verification commands above. Tests and package smoke checks must remain
independent of live model services. Report reproducible issues through the
[issue tracker](https://github.com/SoumyadipRoy16/chronos/issues).

## License

MIT. See [LICENSE](LICENSE).

<div align="center">

**Your development history, ready to investigate.**

<p align="center">
  <img src="https://raw.githubusercontent.com/SoumyadipRoy16/chronos/main/docs/assets/chronos-banner.svg" alt="CHRONOS" width="800">
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/SoumyadipRoy16/chronos/main/docs/assets/chronos-demo.gif" alt="15-second staged terminal demo: pytest fails after an HTTPX upgrade; Chronos identifies the package bump and commit, followed by the Git patch." width="800">
</p>

<sub>15-second staged demo · real pytest/Git/Chronos tools · scripted LLM response revealed after 3 seconds of edited playback, not a latency benchmark.<br>
[Transcript & reproduction](scripts/demo/README.md) · [Asciinema recording](docs/assets/chronos-demo.cast)</sub>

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
| Import Bash, Zsh, and Fish history; capture live Bash/Zsh/Fish activity | See code changes, failed commands, and package/environment drift | Ask questions with local Ollama or browse an interactive Textual timeline |

**Local by default.** Collection, diffs, and the timeline work without an LLM.
AI uses Ollama by default; cloud providers require explicit selection or opt-in
fallback. Secret patterns are redacted before storage. See the
[privacy details](#privacy-and-execution-boundaries) for the boundaries.

> **Early release · v0.2.2** — Install from this repository. Historical comparisons
> need recorded snapshots; Chronos cannot recover state from before collection began.

## Explore the guide

[Shell hooks](#live-shell-hooks) · [Git hooks](#automatic-git-snapshots) ·
[Doctor](#health-diagnostics) · [Interactive TUI](#interactive-timeline) ·
[Development](#development-and-verification) · [Packaging](#packaging) ·
[Troubleshooting](#troubleshooting)

## Requirements

- Python **3.11+**, Git, and SQLite with **FTS5** support.
- Linux or macOS. Live hooks support **Bash 5+**, **Zsh**, and **Fish 3.7+**.
- Ollama and a tool-capable model for local AI investigations. Collection,
  comparisons, and timeline browsing work without a model server.
- Node/npm, Rust, and uv are optional snapshot inputs; missing tools are recorded
  as unavailable. Python packages describe the interpreter running Chronos.

## Installation

The PyPI distribution is `chronos-agentic-cli`; the terminal command is `chronos`.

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
| `chronos hook bash` | Print a Bash hook; also supports `zsh` and `fish` |
| `chronos tui --repo .` | Browse the interactive timeline |
| `chronos git-hook install --repo .` | Append automatic Git snapshot hooks |
| `chronos git-hook uninstall --repo .` | Remove only Chronos Git hook blocks |
| `chronos doctor --repo .` | Check local storage, hooks, and Ollama |
| `chronos bisect --good <ref> --bad <ref> --cmd "pytest -q"` | Find a regression in an isolated temporary worktree |
| `chronos export --from 1 --to 2` | Print a redacted Markdown incident summary |
| `chronos prune --older-than 90 --vacuum` | Remove old evidence and reclaim disk space |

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
Schema version 4 includes retention state and snapshot pins, alongside ingestion
checkpoints, commit records, and hook-event
deduplication. Initialization upgrades earlier schemas while preserving records. Collectors populate the standalone `timeline_fts` index in the same
transaction as their source records; direct SQL edits do not update it automatically.

## Lockfile and container drift

Snapshots record SHA-256 digests of root-level `uv.lock`, `package-lock.json`,
`poetry.lock`, `Cargo.lock`, `Dockerfile`, `docker-compose.yml`, `pnpm-lock.yaml`,
`yarn.lock`, and `compose.yaml`. File contents are never stored or indexed.
Missing files are recorded as absent; unreadable files, symlinks, special files,
files over 32 MiB, and files modified while being read are unobserved.

When Docker is installed, snapshots optionally use a read-only
[`docker ps --format`](https://docs.docker.com/reference/cli/docker/container/ls/)
request to record running container names and image references (tags or IDs).
The request has a three-second timeout. Missing Docker, an unavailable daemon,
or malformed output does not fail a snapshot. Set `CHRONOS_COLLECT_DOCKER=0` to
disable this collection, including in shell and Git-hook workers.

Docker observations cover the **configured daemon**, not just this repository's
containers. Keep Docker context consistent when comparing snapshots. Names and
images pass through secret redaction; container environment variables, commands,
labels, credentials, and logs are not requested. Image tags are references, not
content digests: replacing an image behind the same tag cannot be detected.

`chronos diff --from 1 --to 2` and the TUI **Env Drift** tab show added, removed,
and changed file digests and container images. The TUI also shows the selected
snapshot's recorded values. Unavailable observations and older snapshots without
these fields remain unknown; they never imply a file or container was removed.
No database migration is needed for these additive fingerprint fields.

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

## Isolated regression bisection

```sh
chronos bisect --good v1.0 --bad HEAD --cmd "python -m pytest -q" --repo .
chronos bisect --good HEAD~10 --bad HEAD --cmd "python check.py" --timeout 30
```

Chronos resolves both refs to commits and requires good to be a distinct ancestor
of bad. After you confirm the displayed command, it creates a disposable detached
[Git worktree](https://git-scm.com/docs/git-worktree), validates both endpoints,
and uses Git's bisection algorithm to find a first bad commit, including across
merge history. It reports the commit, redacted test output, and recorded environment
drift between that commit and its first parent when comparable snapshots exist.
Snapshot context is not proof of causation.

Chronos does not check out, clean, reset, or stash your active working tree or
index. Its Git operations disable hooks, fsmonitor, checkout filters, and recursive
submodule updates. Every trial starts from a clean checkout **inside the temporary
worktree**, so generated files and tracked edits cannot contaminate the next trial.
An existing bisection session in your active worktree is preserved.

The test command is parsed as one executable invocation with `shell=False`.
Pipes, redirection, expansion, and chained shell commands are not interpreted;
use a reviewed script for complex tests. Commands containing inline credentials
or redacted text are refused. Dependencies must already be available in the
interpreter/environment you choose; Chronos does not install them or initialize
submodules.

**A worktree is isolation for Git state, not a security sandbox.** A test script
can access the network, shared Git refs/objects, your environment, or absolute
paths outside its working directory. Only confirm commands you trust. Confirmation
is required on every invocation, including noninteractive usage.

Exit `0` means good, `1`–`124` mean bad, and `125` skips an untestable commit.
Signals and exit codes `126` or higher abort the run. Skips that prevent a unique
answer are reported as inconclusive. The search assumes a reproducible test and
a good-to-bad transition; fluctuating or later-fixed regressions can mislead bisection.

`--timeout` bounds each trial (default 60 seconds, maximum 3600). A timeout aborts;
it never labels the commit bad. The test process group is terminated on completion,
timeout, and interruption, including ordinary background children. Processes that
explicitly detach into a new session are outside that group. Output is captured
in memory and redacted before display; output exceeding 64 KiB is omitted entirely.
Git operations have a separate 15-second timeout, and searches stop after 128 steps.

A `finally` cleanup removes only the worktree created by that run, even on failed
tests or interruption. If Git refuses removal, Chronos reports failure and leaves
the temporary path available for recovery instead of claiming cleanup succeeded.
An uncatchable process kill can also require manual cleanup with `git worktree remove`.

## Incident export

```sh
chronos export --from 1 --to 2
chronos export --from yesterday --to now --repo . --output incident.md
chronos export --from 1 --to 2 --format json --output incident.json
```

The default output is plain Markdown suitable for reviewing and pasting into a
GitHub Issue: snapshot times and commit range, recorded OS/runtime summaries,
package/lockfile/container drift, environment key-name changes, and failed commands.
It reuses the read-only timeline diff; no model is called and nothing is posted
or uploaded. Commands without a known cwd remain explicitly labeled unknown.
Successful commands are omitted.

Export applies secret redaction again, removes terminal control sequences, replaces
known repository/home path prefixes with placeholders, and escapes Markdown/HTML
in evidence. Raw file contents and environment values are not included. Review the
report before sharing: pattern-based redaction cannot identify every private fact.
`--output` creates a new file with mode `0600` and refuses existing files or symlinks.
Without that option, stdout contains only the report, suitable for shell redirection.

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

For Fish, use its source pipeline:

```fish
chronos hook fish | source
```

The Fish implementation registers [`fish_preexec` / `fish_postexec`](https://fishshell.com/docs/current/language.html#event-handlers)
without replacing existing handlers. It uses whole-second epoch start times and
Fish's millisecond `CMD_DURATION`. Because Fish executes builtin pipeline producers
synchronously, entries whose command plus cwd exceed 768 characters are skipped
to keep the UTF-8 payload below a 4 KiB pipe buffer. This avoids blocking the prompt
if the recorder is slow; skipped entries can still be imported from saved history.

For startup-file integration with an installed `chronos` executable, add
`eval "$(chronos hook bash)"` to `.bashrc`, or
`eval "$(chronos hook zsh)"` to `.zshrc`, or `chronos hook fish | source` inside an
interactive guard in `~/.config/fish/config.fish`. Chronos only prints the hook; it never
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

Schema version 4 retains hook-event deduplication and adds maintenance metadata.
Run `chronos init` to upgrade an existing database before pruning.
No hook reads `.env` files or runs the captured command a second time.

## Automatic Git snapshots

```sh
chronos git-hook install --repo .
chronos doctor --repo .
chronos git-hook uninstall --repo .
```

Opt in to background snapshots after checkout, merge, and rewrite operations
(such as amend/rebase). The installer appends marked Chronos blocks to
`post-checkout`, `post-merge`, and `post-rewrite`. It uses Git's effective hooks
directory, honoring `core.hooksPath`, submodules, and linked worktrees
([Git hook semantics](https://git-scm.com/docs/githooks)). A shared
hooks directory affects every working tree that uses it; the background worker
resolves the triggering working tree rather than pinning the installation repo.

Existing shell-hook bytes remain intact. New hooks use mode `0755`; existing
permission bits are preserved while execute bits are enabled. Repeated installation
is a no-op. Uninstall removes only the marked block, restores the original bytes
and permissions, and deletes a Chronos-created hook only when no user additions
remain. An empty `.chronos-hook.lock` file is retained to coordinate concurrent
installers. Installation preflights all three hooks before editing and rejects
symlinks, hardlinks, non-shell interpreters, interpreter flags, CRLF scripts, and
malformed or duplicated Chronos markers.

The appended block leaves user stdin/stdout intact and preserves the preceding
exit status. Existing logic still controls execution: an earlier `exit`, `exec`,
failing `set -e` command, or a changed working directory can bypass or prevent
collection. Review such hooks before enabling integration. No existing logic is
rewritten to force the collector to run.

Snapshots are best effort and non-blocking, with all background streams detached.
They use the same redaction and storage path as `chronos snapshot`, make no model
requests, and inherit `CHRONOS_DB_PATH`. Rapid Git operations can finish before a
worker reads HEAD; the snapshot reflects the state observed by that worker.
The hook pins the current Python executable; uninstall/reinstall after moving
or replacing its environment. Shell-triggered snapshots and Git hooks can overlap.

## Health diagnostics

`chronos doctor --repo .` renders an actionable Rich table for Python, SQLite
FTS5, database schema/integrity, Bash/Zsh/Fish integration, Git hooks, and Ollama.
Use `--timeout 5` to increase the default two-second database/HTTP check budget
(maximum ten seconds). Git discovery has a separate five-second timeout.

Doctor opens the database read-only, never creates/migrates it, and never sources
startup files or executes suggested repairs. Missing optional integrations are
warnings; failures such as unavailable FTS5, corruption, or a newer incompatible
schema produce exit code `1`. Warnings alone produce exit code `0`.

New Bash/Zsh/Fish hook scripts export `CHRONOS_SHELL_HOOK` when activated. Doctor reports
that inherited signal, **not independently verified parent-shell state**. Reload
`chronos hook bash` / `chronos hook zsh`, or source `chronos hook fish`,
in a fresh shell to get the signal after
upgrading. Without it, activation is unknown; startup-file text is not proof.
Fish uses `chronos hook fish | source`; saved Fish history ingestion also remains available.

Ollama diagnostics issue only a bounded [`GET /api/tags`](https://docs.ollama.com/api/tags)
to the configured loopback
server and check whether the configured model is listed. Non-local URLs, credentials
in URLs, and redirects are not followed; proxy environment variables are ignored.
Cloud models are skipped. Doctor does not send prompts, history, or API keys.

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
Real hook tests require Bash 5+, Zsh, and Fish 3.7+; install modern Bash on macOS and put it
on PATH before running the suite. Zsh/Fish tests skip only when the corresponding shell is unavailable.
`CHRONOS_TEST_FISH` can select a locally installed Fish binary; Fish integration
tests use a pseudo-terminal to exercise actual interactive execution events.

[GitHub Actions CI](.github/workflows/ci.yml) runs on Linux and macOS with Python
3.11, 3.12, 3.13, and 3.14. Each job installs the locked dependencies, checks Ruff
and formatting, runs the tests, builds distributions, and smoke-tests the wheel
in a separate environment. CI installs all three required shells and needs no API keys.

## Database retention

```sh
chronos init                         # Upgrade existing databases to schema 4.
chronos prune --older-than 90
chronos prune --older-than 90 --keep-snapshots 3 --vacuum
```

Pruning is an explicit, permanent deletion operation. It removes shell events and
snapshots **strictly before** the UTC cutoff, with their dependent Git/package
records, deduplication markers, and dangling FTS entries in one transaction.
Records exactly on the cutoff are retained. Invalid timestamps are retained and
reported instead of being guessed.

By default, the newest snapshot in **each repository** is kept; use
`--keep-snapshots N` to change that count, or `0` to disable this protection.
Snapshots referenced by the `snapshot_pins` table are always preserved. The pin
registry is a storage-level facility; there is no pin/unpin CLI in this release.
Protected snapshot evidence can therefore be older than the requested cutoff.

A fixed retention watermark prevents later imports or delayed hook events from
reintroducing shell records older than the last prune cutoff. Source checkpoints
are retained so unchanged history remains idempotent. The watermark only moves
forward; it is not an automatic recurring cleanup policy. This affects imports
from every repository in the database, including previously unseen old histories.
The command never truncates or edits your actual shell history files.

`--vacuum` runs SQLite `VACUUM` after the deletion transaction commits. It can
require extra disk space and an exclusive write lock. If it fails, the command
reports that pruning already committed and exits nonzero; close other connections
and retry. Without vacuum, SQLite may retain freed pages for reuse.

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
Nothing is published by local builds or the CI workflow. Publishing is confined
to the tag-triggered release workflow described below.

## PyPI release automation

[release.yml](.github/workflows/release.yml) runs on pushed `v*` tags. It first
reuses the Linux/macOS Python 3.11–3.14 CI matrix (Ruff, formatting, pytest, builds,
and installed-wheel smoke tests). A separate build job checks that the tag exactly
matches `v` plus the version in `pyproject.toml`, builds distributions, smoke-tests
the wheel, and uploads those verified artifacts. The publishing job downloads
only those artifacts and uses [PyPI Trusted Publishing](https://docs.pypi.org/trusted-publishers/using-a-publisher/).
Only that job has `id-token: write`; no PyPI password or long-lived token is used.

Before the first release, configure the PyPI project/pending publisher for:

| Setting | Value |
| --- | --- |
| Project | `chronos-agentic-cli` (must be available or controlled by you) |
| GitHub owner | `SoumyadipRoy16` |
| Repository | `chronos` |
| Workflow | `release.yml` |
| GitHub environment | `pypi` |

Create the matching `pypi` GitHub environment and configure its release protections.
Update the package version and lockfile together, verify locally, then intentionally
create and push the matching tag. This implementation does not create tags or
publish a package; the publisher/environment still require account-side setup.

Once a release from **this repository** has been published and verified, installation
can use the index package:

```sh
uvx --from chronos-agentic-cli chronos --help
pipx install chronos-agentic-cli
```

Until then, use the checkout-based installation above. For a one-off run directly
from a checkout:

```sh
uvx --from . chronos --help
```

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

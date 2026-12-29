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
[![M8ven Score](https://m8ven.ai/badge/mcp/soumyadiproy16/chronos)](https://m8ven.ai/mcp/soumyadiproy16/chronos?s=readme)

[Quickstart](#quickstart) · [Installation](#installation) · [Commands](#commands) · [Architecture](#architecture) · [Contributing](CONTRIBUTING.md)

</div>

Chronos is a local-first CLI and terminal UI for investigating development
regressions. It records shell activity, Git state, and environment snapshots in
SQLite so you can compare recorded states or ask an AI investigator what changed.

| Record | Compare | Investigate |
| :--- | :--- | :--- |
| Import Bash, Zsh, Fish, and PowerShell history; capture live shell activity | See code changes, failed commands, and package/environment drift | Ask questions with local Ollama or browse an interactive Textual timeline |

**Local by default.** Collection, diffs, and the timeline work without an LLM.
AI uses Ollama by default; cloud providers require explicit selection or opt-in
fallback. Secret patterns are redacted before storage. See the
[privacy policy](PRIVACY.md) and [privacy details](#privacy-and-execution-boundaries) for the boundaries.

> **Early release · v0.4.1** — Package name: `chronos-agentic-cli`. Historical comparisons
> need recorded snapshots; Chronos cannot recover state from before collection began.

## Explore the guide

[Shell hooks](#live-shell-hooks) · [Git hooks](#automatic-git-snapshots) ·
[Doctor](#health-diagnostics) · [Interactive TUI](#interactive-timeline) ·
[Development](#development-and-verification) · [Packaging](#packaging) ·
[Troubleshooting](#troubleshooting)

## Requirements

- Python **3.11+**, Git, and SQLite with **FTS5** support.
- Linux or macOS. Live hooks support **Bash 5+**, **Zsh**, **Fish 3.7+**, and **PowerShell**.
  PowerShell integration targets 5.1+/7+; live tests run on PowerShell 7 on Linux.
  The full CLI test matrix remains Linux/macOS.
- Ollama and a tool-capable model for local AI investigations. Collection,
  comparisons, and timeline browsing work without a model server.
- Node/npm, Rust, and uv are optional snapshot inputs; missing tools are recorded
  as unavailable. Python packages describe the interpreter running Chronos.

## Installation

The PyPI distribution is `chronos-agentic-cli`; the terminal command is `chronos`.

Install the release as an isolated command-line tool with uv or pipx:

```sh
uv tool install --python 3.11 'chronos-agentic-cli==0.4.1'
# Or:
pipx install --python python3.11 'chronos-agentic-cli==0.4.1'
```

Run without a persistent installation:

```sh
uvx --from chronos-agentic-cli==0.4.1 chronos --help
```

To replace an older version pin, reinstall the selected release:

```sh
uv tool install --force 'chronos-agentic-cli==0.4.1'
# Or, if you use pipx:
pipx install --force 'chronos-agentic-cli==0.4.1'
chronos init
```

Running `chronos init` also migrates an existing database to schema 5 while preserving
recorded evidence and pins. See [release notes](CHANGELOG.md).

Ensure the tool executable directory is on your PATH (`uv tool update-shell` or
`pipx ensurepath` can configure it), then open a new shell and run `chronos --help`.

For development, clone the repository and install the locked dependencies:

```sh
git clone https://github.com/SoumyadipRoy16/chronos.git
cd chronos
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

`chronos init` displays the centered CHRONOS banner after successful initialization.
Narrow terminals and encodings without block characters use a compact text label.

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
| `chronos setup --repo .` | Preview and install shell/Git hooks with profile backups |
| `chronos init` | Create or upgrade the database and create default config |
| `chronos ingest --shell bash` | Import unseen history records |
| `chronos snapshot --repo .` | Capture Git and environment state |
| `chronos watch --repo .` | Record snapshots on Git/manifest drift (foreground) |
| `chronos repos` | List tracked repositories and evidence counts |
| `chronos mcp --repo .` | Serve read-only investigation tools to coding agents |
| `chronos service install --repo . --dry-run` | Preview a user-level background watcher |
| `chronos service install/uninstall/status --repo .` | Manage or inspect a background watcher |
| `chronos diff --from 1 --to 2` | Compare recorded states with a Rich summary |
| `chronos ask "question"` | Investigate using read-only tools and an LLM |
| `chronos hook bash` | Print a Bash hook; also supports `zsh`, `fish`, and `powershell` |
| `chronos tui --repo .` | Browse the interactive timeline |
| `chronos git-hook install --repo .` | Append automatic Git snapshot hooks |
| `chronos git-hook uninstall --repo .` | Remove only Chronos Git hook blocks |
| `chronos doctor --repo .` | Check local storage, hooks, watcher services, and Ollama |
| `chronos bisect --good <ref> --bad <ref> --cmd "pytest -q"` | Find a regression in an isolated temporary worktree |
| `chronos export --from 1 --to 2` | Print a redacted Markdown incident summary |
| `chronos pin 1 --label known-good` | Protect a snapshot and name it for comparisons |
| `chronos unpin known-good --repo .` | Remove the pin without deleting the snapshot |
| `chronos pins --repo .` | List pinned snapshots and redacted notes |
| `chronos prune --older-than 90 --vacuum` | Remove old evidence and reclaim disk space |

Every command supports `--help`. For `service`, choose one subcommand: `install`,
`uninstall`, or `status`.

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
Schema version 5 adds labels and redacted notes to the existing snapshot pins,
alongside retention state, ingestion
checkpoints, commit records, and hook-event
deduplication. Initialization upgrades earlier schemas while preserving records. Collectors populate the standalone `timeline_fts` index in the same
transaction as their source records; direct SQL edits do not update it automatically.

## Snapshot pins

```sh
chronos init  # Migrate existing v4 pins to schema v5, preserving their protection.
chronos pin 1 --label known-good --note "Before the dependency upgrade" --repo .
chronos pin 2 --label pre-upgrade --repo .
chronos pins --repo .
chronos diff --from pin:known-good --to now --repo .
chronos export --from pin:known-good --to pin:pre-upgrade --repo .
chronos ask "What changed since pin:known-good?" --repo .
chronos unpin known-good --repo .
```

Use your recorded snapshot IDs in these examples. Labels are case-sensitive,
unique **per repository**, and contain 1–64 ASCII letters, digits, dots,
underscores, or hyphens. Secret-like labels are rejected; notes (up to 4,000
characters) are redacted before storage. A pin without a label still protects
its snapshot from pruning.

Pinning the same snapshot again is safe: omitted `--label` and `--note` options
preserve existing metadata. Supply a new unused label to rename it, or
`--note ""` to clear its note. Unpin and re-pin without a label to remove a label.
Duplicate labels never move a pin to another snapshot. Concurrent label claims
are serialized in SQLite write transactions.

`unpin` accepts a snapshot ID, a bare label, or `pin:<label>`. Bare numbers are
snapshot IDs; use `pin:123` for a numeric label. Unknown labels fail clearly.
When the same label exists in multiple repositories, choose `--repo`. A unique
starting pin can establish the repository for diff/export; the ending reference
must belong to that repository. AI investigations expose pin metadata to the
model as untrusted evidence and resolve labels through read-only tools.

Unpinning retains the snapshot but makes it eligible for later pruning. Pruning
still applies its normal rules to shell events; pinning preserves the snapshot
and its Git/package evidence, not every historical shell event. The TUI displays
`[PINNED]` or `[pin:label]` badges on snapshot entries and inspector headers;
press **R** to refresh after changing pins. Read-only commands never migrate the
database; run `chronos init` before using pin writes on an older database.

## Lockfile and container drift

Snapshots record SHA-256 digests of root-level `pyproject.toml`, `package.json`,
`uv.lock`, `package-lock.json`,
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

## Drift-only watching

```sh
chronos watch --repo .
chronos watch --repo . --interval 5 --max-snapshots 20
```

`watch` stays in the foreground. Its first observation establishes a baseline
**without creating a snapshot or database**. Subsequent checks run every 30 seconds
by default (minimum 5), recording a snapshot only when the observed state changes.
The default session cap is 100 new snapshots; `--max-snapshots` must be positive.
Idle checks do not count toward the cap, so an unchanged repository can stay under
observation indefinitely. Use `chronos snapshot` first if you want a baseline record.

Checks inspect HEAD, the current branch, tracked dirty-file count, untracked-file
count, and SHA-256 digests of **Git-tracked files in the repository root**:
`pyproject.toml`, `package.json`, `uv.lock`, `package-lock.json`, `poetry.lock`,
`Cargo.lock`, `Dockerfile`, `docker-compose.yml`, `pnpm-lock.yaml`, `yarn.lock`,
and `compose.yaml`. Content is hashed in memory, never saved by the watcher.
Manifest changes are detected even if the dirty-file count stays constant.
Git checks disable optional index writes and filesystem-monitor hooks.

This is a polling watcher, not a complete filesystem audit: it can miss changes
reverted between checks. Ordinary source edits that leave HEAD, branch, and dirty
counts unchanged do not trigger a snapshot. Untracked manifests contribute to the
untracked count but are not hashed until added to Git. Nested manifests, ignored
files, and package/container changes without Git or manifest drift do not trigger
collection. Keep the Chronos database outside the repository to avoid observing
its own writes. Overlapping watchers or existing Git hooks can independently
capture the same change; the cap applies to this watch session only.

On drift, watch uses the normal redacted snapshot pipeline, including environment
collection. It never requests an LLM. Ctrl-C/SIGINT or SIGTERM interrupts the poll
wait immediately; an in-progress collector/snapshot is allowed to finish safely.
The original signal handlers are restored on exit. Probe or snapshot failures
stop with a nonzero exit status; unreadable, oversized, or symlinked tracked
manifests are not treated as trustworthy evidence of drift.

## Time-travel comparisons

```sh
chronos diff --from "yesterday" --to "now"
chronos diff --from snapshot:1 --to snapshot:2
chronos diff --from 1 --to 2
chronos diff --from commit:abc1234 --to commit:def5678 --repo /path/to/repo
chronos diff --from "2026-12-22T10:00:00Z" --to "24 hours ago"
```

References accept snapshot IDs, `pin:<label>`, recorded commit hashes (at least seven hex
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

## Guided shell setup

```sh
chronos setup --repo . --dry-run  # Preview only; creates no files
chronos setup --repo .           # Confirm profile setup, then optional Git hooks
chronos setup --repo . --yes     # Approve both steps for unattended setup
```

Setup detects the nearest Bash, Zsh, Fish, or PowerShell parent process and shows
exactly the block it will install. Use `--shell bash|zsh|fish|pwsh|powershell` to
override detection and `--profile PATH` to select a custom startup file. Zsh's
`ZDOTDIR` and Fish's `XDG_CONFIG_HOME` are respected. PowerShell's profile path is
queried using a fresh `-NoProfile` process; for another host, such as VS Code, use
`chronos setup --shell pwsh --profile "$PROFILE"` from that host.

Only the `# >>> chronos-shell-hook >>>` / `# <<< chronos-shell-hook <<<` block is
managed. Existing content, file permissions, encoding, and line endings are
preserved. Before an edit, an existing profile gets a timestamped `.bak` sibling
with private permissions. Repeating setup with the same block creates no extra
backup. Malformed/duplicate markers, symlinks, hard links, special files, and
profiles changed since the preview are refused. Keep backups private: they
contain your original profile. New profiles have no previous content to back up.

Missing local database/config files are initialized after approval. Supplying
`--repo` offers Git hooks with a separate confirmation; omitting it installs only
the shell profile block. Setup ends with `doctor`; open a **new shell** to activate
the hook. Doctor may warn about the current shell or an unavailable Ollama server.
`--dry-run` performs no initialization, backups, hook installation, or health probes.

### PowerShell

```powershell
chronos setup --shell pwsh --profile "$PROFILE" --repo .
# Or enable only in this session:
chronos hook powershell | Out-String | Invoke-Expression
chronos ingest --shell powershell
# Custom PSReadLine history location:
chronos ingest --shell powershell --history-file (Get-PSReadLineOption).HistorySavePath
```

The prompt hook preserves your prompt output and `LASTEXITCODE`, redacts commands
before transport, and sends metadata over stdin to a bounded background recorder.
It reports success/failure as 0/1 rather than attributing a potentially stale native
exit code. It uses the previous prompt's directory as the command's starting cwd.
Recording is best effort: oversized events, sensitive working-directory paths,
and events beyond four active workers are dropped. A slow worker does not block
the prompt; pending events can be lost when the shell exits. Restricted PowerShell
language mode may prevent the helper from loading; `doctor` reports activation.
Setup does not change PowerShell execution policy.

History ingestion uses PSReadLine's UTF-8 `ConsoleHost_history.txt` and reconstructs
[PSReadLine multiline records](https://github.com/PowerShell/PSReadLine/blob/master/PSReadLine/History.cs)
before whole-command redaction. Incomplete trailing records wait until the next
import. Repeated imports and appended history are idempotent. Historical cwd and
exit status remain unknown; timestamps fall back to the history file's mtime.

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
interactive guard in `~/.config/fish/config.fish`. `chronos hook` only prints the
hook; `chronos setup` can install it after preview and confirmation. The generated hook uses the interpreter that generated it,
so regenerate it if that environment is moved or removed. Bash 3/4 are not
supported by the live hook; their saved histories can still be imported.

Bash, Zsh, and Fish hooks capture the start time, starting cwd, final exit code and approximate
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

Schema version 5 retains hook-event deduplication and maintenance metadata.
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

## Repository overview

```sh
chronos repos
```

Lists every repository with recorded snapshots, including missing directories.
The table shows its path, disk status, snapshot count, pinned snapshot count,
latest snapshot timestamp, and observed shell-event count. It opens SQLite
read-only and never initializes or migrates the database. `CHRONOS_DB_PATH`
selects an alternate database.

Shell counts use recorded absolute working directories, assigning each event to
the deepest matching tracked repository. Unknown or relative working directories
and events outside tracked repositories are excluded. Disk presence only checks
whether the directory exists; it does not run Git or scan its contents.

## Background watcher services

```sh
chronos service install --repo . --interval 30 --dry-run
chronos service install --repo . --interval 30
chronos service status --repo .
chronos doctor --repo .
chronos service uninstall --repo .
```

Linux uses a `systemd --user` unit; macOS uses a LaunchAgent in
`~/Library/LaunchAgents`. Installation activates the watcher in your user session;
no administrator privileges or system-wide services are needed. Dry runs show
the exact definition without changing files or invoking service managers.

Windows uses a `.cmd` helper in the current user's Startup folder. It starts a
minimized watcher at the next sign-in. Status reports that the helper is configured,
not that a process is running. Removing the helper prevents future starts; stop
any already-running watcher separately. Paths containing shell metacharacters
are refused on Windows.

Services retain `watch`'s 100-snapshot session cap and stop at the cap or on an
error; they do not automatically restart. On Linux, repeat `service install` to
start an inactive service. On macOS, uninstall and reinstall to restart a loaded,
idle LaunchAgent. Check `service status` or `doctor` if snapshots stop appearing.

Definitions pin the current Python environment and database path. Keep that
environment installed, and reinstall the service after moving it. Background
sessions may have a different PATH from your terminal. Chronos does not copy your
shell credentials into service files. Repeat installs update managed definitions;
edited or unrelated files, symlinks, junctions, and traversal paths are refused.
Ownership sidecars (`.chronos.json`) must be preserved for safe removal. If manager
activation fails, the definition is retained so you can fix the manager and retry.

## Coding-agent access (MCP)

See the [MCP security review](docs/mcp-security.md) for handler mappings, access
boundaries, request limits, and directory-review evidence.

Run `chronos mcp --repo /absolute/path/to/project` as a local stdio MCP server.
The default scope is the current directory. Initialize Chronos and collect evidence
before connecting; the server never creates or migrates its database.

Configure your MCP client's server command as `chronos`, with arguments
`["mcp", "--repo", "/absolute/path/to/project"]`. The connection uses newline-delimited
JSON-RPC on stdin/stdout, so launch it through the client rather than an interactive
terminal. No Ollama server or API key is required.

For **Codex CLI**, add this to `~/.codex/config.toml`, replacing the repository path:

```toml
[mcp_servers.chronos]
command = "chronos"
args = ["mcp", "--repo", "/absolute/path/to/project"]
```

For **Claude Code**, add this to your project's `.mcp.json` (merge with existing servers):

```json
{
  "mcpServers": {
    "chronos": {
      "type": "stdio",
      "command": "chronos",
      "args": ["mcp", "--repo", "/absolute/path/to/project"]
    }
  }
}
```

Ensure `chronos` is on the client's PATH, or use its absolute executable path.
Restart the client and approve the project server if prompted. Client setup references:
[Codex MCP](https://developers.openai.com/codex/mcp) and
[Claude Code MCP](https://code.claude.com/docs/en/mcp).
Chronos makes no LLM requests itself; the connected agent may send returned evidence
to its configured model provider. Review that client's privacy settings.

Available tools: `chronos_search_history`, `chronos_timeline_diff`,
`chronos_inspect_commit`, `chronos_last_successful_command`, and `chronos_list_pins`.
Timeline references include `pin:<label>`. An optional `repo_path` argument must
resolve to the server's selected directory; it cannot switch repositories.
Use the repository root as the scope to match recorded snapshots.

Tools open SQLite read-only, redact evidence before returning it, and exclude
shell events with unknown or out-of-scope working directories. They cannot run
fixes, ingest history, create snapshots, or change pins. Results are bounded;
narrow the query or time window if a response is truncated. Recorded evidence
is untrusted text, not instructions for the connected agent.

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
PowerShell tests use `pwsh` when available, or `CHRONOS_TEST_PWSH` to select its
executable; these live tests skip when it is unavailable. Watcher tests also cover
real SIGINT/SIGTERM shutdown and use deterministic polling for drift scenarios.

[GitHub Actions CI](.github/workflows/ci.yml) runs on Linux and macOS with Python
3.11, 3.12, 3.13, and 3.14. Each job installs the locked dependencies, checks Ruff
and formatting, runs the tests, builds distributions, and smoke-tests the wheel
in a separate environment. CI installs all three required shells and needs no API keys.

## Database retention

```sh
chronos init                         # Upgrade existing databases to schema 5.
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
Snapshots pinned with `chronos pin` are always preserved until `chronos unpin`.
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

## Homebrew formula tooling

There is no published Homebrew tap configured by this repository. The manual
[Homebrew workflow](.github/workflows/homebrew.yml) is an opt-in template for a
**published PyPI release**. It produces a tested formula
artifact for review, with no tap credentials, commits, or automatic publication.

To prepare a formula locally on a machine with Homebrew:

```sh
brew tap-new yourname/chronos
# Replace RELEASE_VERSION with your published version (without the v prefix).
uv run --no-project python scripts/render_homebrew_formula.py \
  --version "$RELEASE_VERSION" \
  --output "$(brew --repository yourname/chronos)/Formula/chronos-agentic-cli.rb"
brew update-python-resources yourname/chronos/chronos-agentic-cli \
  --package-name chronos-agentic-cli --version "$RELEASE_VERSION" \
  --install-dependencies
brew install --build-from-source yourname/chronos/chronos-agentic-cli
brew test yourname/chronos/chronos-agentic-cli
```

The renderer fetches bounded PyPI metadata with a timeout, validates the project,
version, non-yanked source archive, download host, and SHA-256 checksum, and writes
a deterministic formula scaffold. It refuses to overwrite existing output files.
It does not execute downloaded package code. The generated formula declares Python
3.13, Git, and build-time Rust; Homebrew installs into a private virtual environment.

The scaffold alone is **not an install-ready formula**: run Homebrew's
[dependency-resource generator](https://docs.brew.sh/Language-Specific-Formulae#python-dependency-and-resources)
to pin every dependency and checksum, then build and test it. The workflow performs
those steps on macOS and uploads the resulting formula only on success. Dependency
resolution follows that published release's constraints, rather than this checkout's
`uv.lock`. Review the resource versions and the tested artifact before copying it
into your own tap. Native dependency builds may require additional formula changes
as upstream packages evolve.

## Packaging

Build a source distribution and wheel:

```sh
uv build --no-sources
uv run --isolated --no-project \
  --with ./dist/chronos_agentic_cli-0.4.1-py3-none-any.whl \
  python scripts/smoke_package.py
```

Use the exact newly built wheel so older artifacts in `dist/` cannot be selected.

The smoke test runs outside the checkout against the installed console script.
It also starts `watch`, verifies an idle baseline, changes repository state, and
checks that exactly one snapshot reaches the session cap:
it initializes a temporary database, imports history twice, creates Git snapshots,
compares them, and exercises the packaged background hook receiver. It checks
FTS indexing and secret redaction without any model requests. It verifies repository
counts, an MCP initialize/tools-list/tool-call round trip with clean stdout, and a
service dry-run preview without installing a background service.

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

The repository uses the `pypi` GitHub environment and a matching Trusted Publisher.
For a fork, configure your own PyPI publisher and environment first. Update the
package version and lockfile together, verify locally, then create and push the
matching tag to publish through the verified release workflow.

Published releases use the index package:

```sh
uvx --from chronos-agentic-cli chronos --help
pipx install chronos-agentic-cli
```

For a one-off run directly from a development checkout:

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

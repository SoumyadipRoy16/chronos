# Changelog

## 0.4.2 — 2026-12-31

- Fix Windows snapshots and watcher manifest hashing: use a native read-only
  file handle instead of unsupported POSIX flags, reject reparse points, and
  preserve binary bytes when hashing.

## 0.4.1 — 2026-12-29

- Complete all four MCP boolean tool hints, with explicit same-named handlers.
- Limit each MCP process to 120 tool calls per rolling minute.
- Publish a privacy policy and MCP security/handler review guide.
- Add annotation, handler, rate-limit and no-network regression coverage.
- Link privacy policy and owner-scoped homepage in package metadata.

## 0.4.0 — 2026-12-25

- Add `chronos repos`: read-only repository summaries with disk status, snapshot
  and pin counts, latest snapshot time, and scoped shell-event counts.
- Document Codex CLI and Claude Code MCP setup, watcher services, and repository
  overviews; extend installed-wheel smoke checks for MCP, repos, and service previews.
- Keep database schema version 5; no new migration is required.

- Add user-level watcher service install/uninstall/status commands, dry-run
  previews, and doctor integration for systemd, launchd, and Windows Startup helpers.

- Add `chronos mcp --repo <path>` for read-only local investigation over JSON-RPC
  stdio, with five tools, fixed repository scope, redacted responses, and no LLM calls.
- Exclude unknown-cwd and symlink-escaped shell evidence from MCP investigations.

## 0.3.1 — 2026-12-25

- Show the README’s CHRONOS lettering in the terminal after successful `chronos init`.
- Center the cyan banner without a background and use a compact ASCII label for
  narrow terminals or encodings that cannot display the block characters.
- Preserve initialization messages, error handling, and all other command output.

## 0.3.0 — 2026-12-25

### Added

- Snapshot pinning with `chronos pin`, `unpin`, and `pins`; repository-scoped labels,
  redacted notes, `pin:<label>` references, prune protection, and TUI pin badges.
- `chronos setup` with a complete preview, explicit confirmation, timestamped profile
  backups, idempotent hook blocks, optional Git hooks, and a final health check.
- PowerShell prompt hooks and idempotent PSReadLine history ingestion, including
  multiline records and redaction before live transport and database storage.
- `chronos watch` with drift-only snapshots, a minimum five-second interval,
  a per-session snapshot cap, and clean SIGINT/SIGTERM shutdown.
- Homebrew formula rendering and a manually triggered macOS workflow template
  that resolves dependencies, builds/tests the formula, and uploads a review artifact.

### Changed

- Schema 5 adds pin labels and notes while preserving existing schema 4 pins.
- Environment fingerprints include `pyproject.toml` and `package.json` digests.
- Doctor reports PowerShell activation; profile and Git hook writers use portable locks.
- README documents installation, setup, pinning, PowerShell, watching, and Homebrew tooling.
- Package smoke coverage includes idle watching and a drift-triggered session limit.

### Upgrading

Install `chronos-agentic-cli==0.3.0` with uv or pipx, then run `chronos init` to
migrate an existing database. The executable remains `chronos`. Existing hook
profiles can be refreshed with `chronos setup`; review its preview before confirming.

PowerShell live integration was tested on PowerShell 7 on Linux. The full CLI CI
matrix covers Linux/macOS on Python 3.11–3.14. The Homebrew workflow is opt-in;
this release does not publish or configure a Homebrew tap.

## 0.2.2 — 2026-12-25

- Published the project under its authorized PyPI name, `chronos-agentic-cli`.
- Retained `chronos` as the CLI command and Python import package.
- Included the collectors, diff engine, AI investigations, TUI, shell/Git hooks,
  diagnostics, environment drift, isolated bisection, exports, and retention tooling.

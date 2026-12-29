# Privacy policy

Effective: 2026-12-29. Applies to the Chronos CLI, TUI and local stdio MCP server
maintained at https://github.com/SoumyadipRoy16/chronos.

## Local data and purpose

Chronos records development evidence to help investigate regressions: Git metadata
and commit messages, shell commands and available cwd/exit/duration information,
package/runtime versions, environment variable names, listening ports, manifest
hashes, optional container metadata, and snapshot pins/notes. It does not collect
raw `.env` contents or environment variable values as snapshot fields.

The SQLite database is stored locally at `~/.chronos/chronos.db`, or at
`CHRONOS_DB_PATH`. Configuration normally lives at `~/.chronos/config.toml`.
Chronos has no built-in analytics or automatic upload of that database to the
maintainer. Local files are not encrypted by Chronos; protect them with OS
permissions and disk encryption if needed.

Secret markers and common credential formats are redacted before persistence and
before investigation responses. Pattern matching cannot identify every secret;
review imported history, exported reports, and evidence shared with other tools.

## Models, MCP clients and other network use

`chronos ask` and TUI AI investigations send redacted questions/evidence to the
configured model provider. The default is local Ollama at localhost:11434.
Explicit cloud configuration or opt-in fallback can send that evidence to an
external provider, subject to that provider's privacy policy. API credentials
are read from the environment when needed, not stored as timeline evidence.
Doctor may contact the configured local Ollama endpoint for a health check.

`chronos mcp` has no HTTP listener, model calls, or remote API calls. It sends
redacted tool results to the local process connected to stdin/stdout. That client
may transmit results to its own model/provider; review its settings before use.
Git inspection uses local commands without fetching remote repositories.

Installing dependencies, optional ecosystem commands, formula-generation tooling,
and following README links may contact third-party services. GitHub, PyPI, M8ven
and any other linked service have their own policies. Their website/badge usage
is separate from Chronos's local evidence database.

## Retention, control and deletion

Evidence stays until you delete it. `chronos prune` removes eligible older events
and unpinned snapshots; pinned snapshots remain protected. Stop watcher processes
and remove shell/Git hooks before deleting data if you want collection to stop.
Deleting the selected database and its SQLite sidecar files after all Chronos
processes stop removes the active local store. Backups and exported reports are
separate copies that you control. File deletion or VACUUM is not a guarantee of
forensic erasure from disks, snapshots or backups.

## Contact and changes

For privacy questions, contact the maintainer through
https://github.com/SoumyadipRoy16/chronos/issues. Issues are public: never include
credentials, private shell history or an unredacted database. This policy's
changes are recorded in the repository's Git history.

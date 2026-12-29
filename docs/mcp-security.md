# MCP security and directory-review evidence

Chronos's transport is **local stdio only**, not an anonymous public HTTP service.
The launching OS user and parent process control access to the pipes, database
and selected repository. Configure only trusted clients, use normal OS access
controls, and do not proxy the server onto a network without a separately designed
authenticated gateway. No OAuth/login endpoint is offered or claimed.
[MCP authorization guidance](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization)
specifically distinguishes stdio from HTTP authorization.

## Explicit handlers

All five public tool names map directly to same-named methods in
[`MCPServer`](../src/chronos/mcp/server.py). Validated arguments and fixed repository
scope are checked before dispatch; recursive redaction and bounded output follow.

| Tool / handler | Reads |
| --- | --- |
| `chronos_search_history` | Scoped SQLite FTS5 shell history, optional time filters |
| `chronos_timeline_diff` | Scoped snapshots, local Git comparisons and environment drift |
| `chronos_inspect_commit` | Validated local commit SHA, message and diff statistics |
| `chronos_last_successful_command` | Latest scoped successful shell event matching a glob |
| `chronos_list_pins` | Up to 100 repository-scoped snapshot pins |

SQLite is opened using `mode=ro`; MCP never initializes/migrates it. Unknown-cwd
and out-of-scope history is excluded. Git reads disable external diffs/textconv.
The server exposes no command execution, fix, ingestion, pin-write, or network tool.
Ollama's localhost:11434 endpoint belongs to separate AI/doctor features, not MCP.

Each tool advertises four explicit boolean annotations: `readOnlyHint=true`,
`destructiveHint=false`, `idempotentHint=true`, `openWorldHint=false`. Idempotence
means repeated calls have no additional mutation effects; results may change as
other local processes update evidence. Annotations describe behavior; they are
not substitutes for enforcement.

## Limits and privacy

Calls execute sequentially, with a 120 tool-call rolling-minute limit per server
process. Excess calls return a tool error without invoking the handler. Restarting
the process resets the limit; it is a local resource guard, not multi-user quota
or network DoS protection. Input frames and output payloads are bounded; local Git
operations have timeouts. See [privacy policy](../PRIVACY.md).

## Review requests for third-party scanners

- Missing handler matches/description coverage: follow the explicit method mapping
  above and the underlying methods in `agent/tools.py` and `core/differ.py`.
- Authentication: classify the OS/process boundary for local stdio; HTTP OAuth is
  not applicable to this transport.
- Network endpoint: scope analysis to the MCP call graph; local AI and doctor
  endpoints remain intentionally available through other CLI commands.
- Publisher identity: the homepage is the owner-scoped GitHub repository, while
  PyPI remains the distribution source. No custom domain ownership is claimed.

`tests/test_mcp.py` covers protocol handshakes, named handlers, annotations,
read-only access, repository isolation, redaction, rate limiting, and blocked
Python socket access. Third-party grades and category labels are controlled by
the reviewing service; documentation does not guarantee they will all say PASS.

# MCP directory submission kit

Status: prepared, not submitted. No verified Glama listing URL is available yet.
The exact-repository PR search found no existing submission on 2026-12-27.
Recheck before submitting; unrelated projects also use the name Chronos.

## Glama listing fields

- Name: Chronos
- Repository: https://github.com/SoumyadipRoy16/chronos
- License: MIT
- Language: Python
- Transport: local stdio, JSON-RPC 2.0
- Category: Developer Tools (or the closest category offered)
- Description: Read-only local investigation of Git commits, shell history,
  snapshot differences, package/environment drift, and pinned snapshots.
- Documentation: https://github.com/SoumyadipRoy16/chronos#coding-agent-access-mcp

Client configuration (replace the path with a repository you have recorded):

```json
{
  "mcpServers": {
    "chronos": {
      "command": "uvx",
      "args": ["--from", "chronos-agentic-cli==0.4.0", "chronos", "mcp",
               "--repo", "/absolute/path/to/project"]
    }
  }
}
```

No model server is required for MCP. Initialize and record local snapshots first.
The server cannot reconstruct missing evidence. Never upload a real shell-history
DB for directory testing; use a temporary database containing synthetic records.

## Before opening the awesome-list PR

1. Sign in to https://glama.ai/mcp/servers and use Add Server, or claim an existing
   exact match if one exists. Complete the site's actual ownership steps.
2. Open the resulting public listing and verify its repository URL matches Chronos.
3. Add a README link using that exact verified listing URL; commit and push it.
   Do not use a guessed URL or claim any rating/badge you haven't received.
4. Re-read the [upstream contribution guide](https://github.com/punkpeye/awesome-mcp-servers/blob/main/CONTRIBUTING.md).
5. Search [existing PRs](https://github.com/punkpeye/awesome-mcp-servers/pulls?q=is%3Apr+SoumyadipRoy16%2Fchronos).
6. Fork the upstream list; create `add-chronos`; add one entry alphabetically in
   the existing Developer Tools category using its current neighboring format.
7. Open a PR against upstream main and complete any current template.

Suggested entry (adjust icons to the list's current legend):

```markdown
- [SoumyadipRoy16/chronos](https://github.com/SoumyadipRoy16/chronos) - Read-only local investigation of Git commits, shell history, snapshot diffs, and environment drift.
```

PR title: `Add Chronos`

PR body to complete only after the backlink exists:

```text
I maintain Chronos, an MIT-licensed Python CLI with a local stdio MCP server.

It exposes five read-only investigation tools: history search, timeline diff,
commit inspection, last successful command, and snapshot pins. Calls are scoped
per repository, SQLite is opened read-only, and evidence is redacted before return.

Installation and client configuration:
https://github.com/SoumyadipRoy16/chronos#coding-agent-access-mcp

Glama listing: <paste the verified public listing URL>
README backlink: <paste a link to the committed README section>

Validation: v0.4.0 passed 499 tests and an installed-wheel MCP handshake/tool-call
smoke test. No write or arbitrary-command tools are exposed over MCP.
```

Remove placeholders and follow the upstream PR template before submitting. Do not
open a placeholder or duplicate PR just to gain visibility.

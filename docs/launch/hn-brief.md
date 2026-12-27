# Show HN factual briefing — not a post draft

[HN guidelines](https://news.ycombinator.com/newsguidelines.html) prohibit generated
text and automated posting. Write the title, introductory comment and replies
yourself. Do not paste an earlier AI-generated title or rewrite this file into a
post using an AI assistant.

Submission URL: https://news.ycombinator.com/submit

Project URL: https://github.com/SoumyadipRoy16/chronos

Reference facts for your own explanation:

- Python 3.11+, Typer/Rich CLI, Textual TUI, SQLite FTS5 storage.
- Snapshot comparisons cover recorded Git state, package observations, lockfile
  digests and shell evidence. Git alone does not record package/environment state.
- Collection and diffs do not need a model. Natural-language investigations use
  LiteLLM with local Ollama by default; cloud fallback is opt-in.
- Five MCP tools expose read-only, repository-scoped evidence to coding agents.
- User-level watcher services and a repository overview shipped in v0.4.0.
- Version 0.4.0 release verification: 499 tests, Ruff, Linux/macOS matrix,
  build and installed-wheel smoke checks.
- MIT license; package name `chronos-agentic-cli`, executable `chronos`.

Runnable command to include where useful:

```sh
uvx --from chronos-agentic-cli==0.4.0 chronos --help
```

Before posting, decide what you can explain from personal experience:

- What real problem prompted you to build this?
- What trade-off did you choose, and why?
- Which part did you implement/review/test personally, including AI assistance?
- What single question would produce useful technical feedback?

Include the limitations in the [launch handoff](README.md), especially prior
recording, isolated Python environments, pattern-based redaction and staged demo.
Stay available to answer questions. Don't solicit votes, comments or submissions,
and don't delete and repost to seek visibility.

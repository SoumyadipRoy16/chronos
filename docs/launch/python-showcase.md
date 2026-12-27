# r/Python showcase comment draft

Owner: review for accuracy, personalize as appropriate, and post only in the
current pinned showcase thread. This is an AI-assisted draft, not a posted comment.
Current thread checked 2026-12-27:
https://www.reddit.com/r/Python/comments/1yctf4f/showcase_thread/

---

**What My Project Does**

I maintain [Chronos](https://github.com/SoumyadipRoy16/chronos), an early-stage
Python CLI and Textual TUI for investigating local development regressions.
It correlates recorded Git snapshots, shell history, installed-package observations
and lockfile digests in SQLite + FTS5. You can compare snapshots without a model,
ask questions through local Ollama, or expose five read-only tools to coding agents
over stdio MCP.

**Target Audience**

Developers investigating “what changed in my environment?” on Linux/macOS.
This is an early release and needs evidence recorded before the regression.
Python package observations reflect the interpreter running Chronos; project
lockfile changes are tracked separately. The implementation was developed with
AI assistance, and the v0.4.0 release passed 499 tests plus installed-wheel checks.

**Comparison**

Git records code history; shell history records commands. Chronos brings those
observations together with recorded environment changes and snapshot comparisons.
It complements Git and dependency lockfiles rather than replacing either.

Storage is local and Ollama is the default AI option. Cloud models are optional;
an external MCP client may send retrieved evidence to its own model provider.
Redaction is pattern-based and cannot identify every possible secret.
The README GIF is a staged example with real tools, a scripted model response,
and edited playback—not a latency benchmark.

Try the CLI:

```sh
uvx --from chronos-agentic-cli==0.4.0 chronos --help
```

Source, demo and setup: https://github.com/SoumyadipRoy16/chronos

What evidence would you want to see before trusting an explanation of an
environment regression? Feedback on snapshot coverage and the TUI is welcome.

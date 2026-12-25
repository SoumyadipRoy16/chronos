# README terminal demo

The 15-second animation is an **edited, staged demonstration**, not a live-model
latency benchmark. It uses real pytest executions, Git commits, SQLite queries,
Chronos investigation tools, and the `chronos ask` CLI/report renderer. Only the
LLM tool-call plan and final response are scripted. No model server or cloud
credentials are used. The scripted response is validated against real tool results.

## Scenario and transcript

1. A disposable Git repository starts with `httpx==0.27.2`. Its pytest test using
   `httpx.Client(app=...)` passes in a separate temporary virtual environment.
2. A second commit pins `httpx==0.28.1`. Installing it makes the same test fail:
   `TypeError: Client.__init__() got an unexpected keyword argument 'app'`.
3. Fixture snapshots record the two observed package versions and commit hashes
   with illustrative yesterday/today timestamps. The recording shows:

   ```text
   $ pytest -q
   TypeError: Client.__init__() got an unexpected keyword argument 'app'
   1 failed

   $ chronos ask "Why did pytest start failing since yesterday?"
   Investigating with demo/scripted
   Root cause: httpx 0.27.2 -> 0.28.1 removed Client(app=...).
   Evidence: pip package drift and the exact dependency commit.
   Suggested fix (not executed): uv pip install httpx==0.27.2

   $ git diff HEAD~1 HEAD -- requirements.txt
   -httpx==0.27.2
   +httpx==0.28.1
   ```

The final command displays the real patch. Chronos's current investigation tools
return commit diff statistics, not patch hunks; the demo does not add a new agent
capability. The response appears three seconds after submitting the question in
the **edited replay**. Actual model response time and accuracy depend on the
selected model, hardware, and evidence. The 100% confidence is part of the scripted
fixture response, not a measured model score.

## Recreate

From the repository root, with `uv`, Git, asciinema 2.x, and
[agg](https://github.com/asciinema/agg) 1.9+ installed:

```sh
uv sync --locked
uv run python scripts/demo/record.py
# Or: uv run python scripts/demo/record.py --agg /path/to/agg
```

The script downloads pinned HTTPX/pytest versions into a temporary environment,
verifies both outcomes, invokes the real CLI with a process-local mocked LLM,
then records an edited replay with asciinema and renders it with agg. It never
changes the user's package environment, Git checkout, or Chronos database.
Temporary fixtures are removed automatically. It writes only:

- `docs/assets/chronos-demo.cast` — text recording; replay with `asciinema play`.
- `docs/assets/chronos-demo.gif` — looping 15-second silent animation.

Recording metadata is reduced to a generic title and terminal dimensions. The
recording contains only synthetic fixture data, not user shell history. The
scripted LLM is confined to this script; production Chronos is unchanged.

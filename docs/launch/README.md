# Chronos launch handoff

Prepared 2026-12-27 for v0.4.0. Channel rules can change; recheck before submitting.
This kit is preparation, not evidence that a post or directory submission is live.

## Owner actions, in order

1. **r/Python:** sign in and review [the prepared comment](python-showcase.md).
   Post it in the [current showcase thread](https://www.reddit.com/r/Python/comments/1yctf4f/showcase_thread/),
   or the latest pinned showcase if that thread has rotated. Do not create a
   standalone showcase post. Reply to installation/architecture questions yourself.
2. **Show HN:** sign in at https://news.ycombinator.com/submit and submit the repository
   URL, https://github.com/SoumyadipRoy16/chronos. Write your own title beginning
   `Show HN:` and your own introductory comment. Use [these factual notes](hn-brief.md)
   as reference, not text to paste. HN prohibits generated text and automated posting.
3. **Glama:** sign in at https://glama.ai/mcp/servers and choose **Add Server**.
   Search for the exact GitHub repository first; claim an existing matching listing
   instead of duplicating it. Use [the listing details](mcp-directory.md).
   Copy the real public listing URL after it exists. Never expose your local history
   database to a hosted inspector; use synthetic evidence for any online test.
4. **MCP awesome list:** add the verified Glama backlink to Chronos's README, then
   follow [the prepared PR steps](mcp-directory.md). No PR has been opened: the
   upstream guide requires that backlink first.
5. Collect installation failures through [GitHub Issues](https://github.com/SoumyadipRoy16/chronos/issues/new/choose).
   Request OS, Python/Chronos versions, exact commands and sanitized output—not raw history.

## Current channel decisions

| Channel | Decision | Source |
| --- | --- | --- |
| r/Python | Use its showcase thread | [Rules](https://www.reddit.com/r/Python/) |
| Show HN | Owner writes and posts; stay available for questions | [Show HN](https://news.ycombinator.com/showhn.html), [HN guidelines](https://news.ycombinator.com/newsguidelines.html) |
| r/commandline | Do not submit under current rules: generative-AI projects and AI-written posts are restricted | [Rules](https://www.reddit.com/r/commandline/) |
| awesome-python | Defer: requires maturity, production readiness, and minimum age; date alone does not establish eligibility | [Guide](https://github.com/vinta/awesome-python/blob/master/CONTRIBUTING.md) |
| agarrharr/awesome-cli-apps | Archived; no submission | [Repository](https://github.com/agarrharr/awesome-cli-apps) |
| punkpeye/awesome-mcp-servers | Prepare now; submit after verified Glama listing/backlink | [Guide](https://github.com/punkpeye/awesome-mcp-servers/blob/main/CONTRIBUTING.md) |

GitHub reports this repository was created on 2026-12-24. Revisit age-based
eligibility on or after 2027-01-24, without treating that as automatic acceptance.
No reminders or automated posts are scheduled.

## Claims to keep accurate

- Local storage and local Ollama by default; not an unconditional zero-cloud guarantee.
- MCP clients may send returned evidence to their configured model provider.
- Pattern-based secret redaction is conservative, not a guarantee of finding all secrets.
- Historical comparisons need recorded snapshots; no recovery of unrecorded past state.
- Environment variable names are observed, not raw values.
- The GIF is staged with real tools, a scripted model response and edited timing.
  It is not a three-second inference benchmark. [Reproduction](../../scripts/demo/README.md).
- Python package observations describe the interpreter running Chronos; a tool
  installed in its own environment is not a complete inventory of every project venv.
- Bisection isolates Git state, but the user-approved test command can have effects
  outside its temporary worktree.
- Linux/macOS have CI coverage. Windows helpers have mocked tests; do not claim
  complete native Windows validation.
- AI-assisted implementation: describe your actual involvement honestly; do not
  claim all code was handwritten or invent a personal production success story.

## First-week follow-through

Record each actual post/PR URL and its date in your own tracker. After 24–48 hours,
review GitHub Insights → Traffic for visitors and clones, and Issues for failed
installs or unclear instructions. Respond with reproducible examples, fix verified
bugs, and publish a changelog entry when a fix ships. Avoid repeated promotional
posts and coordinated upvote/star requests. There is no guaranteed star outcome.

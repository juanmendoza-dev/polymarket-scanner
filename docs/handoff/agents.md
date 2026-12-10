# Agent roles

Three roles. Agent 0's standing prompt is `agent0-prompt.md`; the user pastes it after every `/clear`. Agent 0 writes Agent 1's prompt per job, and Agent 1 writes Agent 2's. Those per-job prompts are deleted once used (the numbered findings and summaries stay).

| agent | model | job |
|---|---|---|
| Agent 0 | Sonnet | Orchestrator. Talks to the user, brainstorms, explains status, does small fixes and doc/roadmap edits, writes handoff prompts. Doesn't do heavy or risky code. |
| Agent 1 | Opus, extra high | Independent blind reviewer. Reads, verifies, mutates copies, runs tests. Edits no `src/` or `tests/`. Delivers findings plus the prompt for Agent 2. |
| Agent 2 | Opus, extra high | Implementer. Takes Agent 1's prompt and does the complex coding in small commits. Writes a numbered summary. |

Flow: Agent 0 with the user picks the job and writes Agent 1's prompt, then Agent 1 reviews and writes Agent 2's prompt, then Agent 2 fixes, then Agent 1 re-checks if the fixes were big. Agent 0 updates `ROADMAP.md` and deletes used prompts.

Agent 0 rules: stay blind (no backtest verdicts in any file before the user unseals), never tune `rule.py`, keep `ROADMAP.md` true, commit and push in small plain-worded commits, no AI attribution. Anything bigger than a small fix gets handed to Agent 1 or 2 with a prompt, not done inline.

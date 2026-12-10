# Agent 1 re-check: the fixes for review 07 (`src/pmscan/research/`)

You are **Agent 1** (Opus, **medium** effort: be focused, don't re-review the whole harness). You wrote review 07. Agent 2 fixed it. Your job is a short, independent check that the fixes work and didn't open new holes. You don't edit `src/` or `tests/`.

## Read first

1. `AGENTS.md`, then `docs/handoff/agents.md`.
2. `docs/handoff/07-review-findings.md` (your own findings) and `docs/handoff/08-implementation-summary.md` (Agent 2's claims: **verify, don't trust**).
3. The changed code: `src/pmscan/research/` (`passes.py` is new; `harness.py`, `holdout.py`, `trials.py`, `strategy.py`) and `tests/research/`. Use `git diff a207f8a..HEAD -- src tests` to see exactly what changed.

## Hard rules

- **Stay blind.** Don't open `data/`. Don't run `pmscan backtest`, `check`, `scan`, `score` or `datacheck`. Synthetic data only. No results in any file.
- **Frozen:** `src/pmscan/weather/rule.py`, `tests/weather/test_golden.py` and fixtures, `tests/weather/test_leaks.py`.
- No edits to `src/` or `tests/`. Scratch and mutation work goes in a copy under your own session scratchpad (copy `src/`, `tests/`, `pyproject.toml`; check the copy's `pmscan` is the one imported).
- Offline tests only. Always `uv run`. No network, wallet, keys or orders.
- Git: pull first. Small plain-worded signed commits, no AI attribution, never force-push `main`. Don't touch `ROADMAP.md` or `AGENTS.md`; Agent 0 does that.

## What to check (in this order, stop at the depth that fits medium effort)

1. **Suite.** `uv run pytest` gives 413 passed? `tests/research` gives 101?
2. **Each critical fix (findings 1-7), one probe each.** Try to repeat your original exploit from review 07 against the new code. Report: still works / closed.
3. **The new code is the new risk.** Look hardest at `passes.py` (spawn, pipes, pickling, child exceptions, a hung or killed child, Windows spawn behaviour) and the new file locks in `trials.py` and `holdout.py` (stale lock after a crash, lock on Windows). Does anything in isolation let a strategy still reach holdout rows or the caller's `Dataset`?
4. **Mutations.** Agent 2 says it covered the 16 survivors from review 07 and gave a mutation table. Re-run that table in a copy (include a no-op control and a pattern-matched guard) and add at least **6 new mutations** of your own on the new code. A surviving mutation is a finding.
5. **Open from 07:** finding 13 (embargo for interleaved holdout weeks) and 16 (what a trial line can reproduce). Closed enough for real data, or not?
6. **Spot-check 6 claims** in `08-implementation-summary.md` against the code.

## Deliverables

**(a) `docs/handoff/09-review-findings.md`.** Open with a verdict: **"Ready"** (to wire to real data) or **"Fix first"**. Then findings with severity (critical / important / minor), evidence (`file:line`, command, output), a suggested fix; the mutation table; the claims list; and what is still unknowable without real data.

**(b) `docs/handoff/agent2-prompt.md`**, only if the verdict is "Fix first". Self-contained for a cold paste, fixes in order, files Agent 2 may and may not touch (same lists as before), blind rules, git rules, the exact test count to end on, and a request for `docs/handoff/10-implementation-summary.md`. Cap about 100 lines. If "Ready", don't write it.

## Closing

Tell the user the verdict, the number of critical and important findings, and any decision you need from them. No backtest-style numbers anywhere; there are none.

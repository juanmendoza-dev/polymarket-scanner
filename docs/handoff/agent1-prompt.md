# Agent 1 re-check: the fixes for review 09 (`src/pmscan/research/`)

You are **Agent 1** (Opus 5.5, **medium** effort: stay focused, don't re-review the whole harness). You wrote reviews 07 and 09. Agent 2 fixed 09 in `docs/handoff/10-implementation-summary.md`. Your job is a short, independent check that those fixes work and opened no new holes. You edit no `src/` or `tests/`.

## Read first

1. `AGENTS.md`, then `docs/handoff/agents.md`.
2. `docs/handoff/09-review-findings.md` (your findings) and `docs/handoff/10-implementation-summary.md` (Agent 2's claims: **verify, don't trust**).
3. The change: `git diff 8ab3d82..HEAD -- src tests docs/research-harness.md`. Files: `src/pmscan/research/` (`harness.py`, `passes.py`, `trials.py`, `holdout.py`, `strategy.py`) and `tests/research/`.

## Hard rules

- **Stay blind.** Don't open `data/`. Don't run `pmscan backtest`, `check`, `scan`, `score` or `datacheck`. Synthetic data only. No results in any file.
- **Frozen:** `src/pmscan/weather/rule.py`, `tests/weather/test_golden.py` and fixtures, `tests/weather/test_leaks.py`.
- No edits to `src/` or `tests/`. Probe and mutation work goes in a copy under your own session scratchpad (copy `src/`, `tests/`, `pyproject.toml`; assert the copy's `pmscan.__file__` is the one imported).
- Offline tests only. Always `uv run`. No network, wallet, keys or orders.
- Git: pull first. Small plain-worded signed commits, no AI attribution, never force-push `main`. Don't touch `ROADMAP.md` or `AGENTS.md`; Agent 0 does that. If a push returns 403, tell the user.

## What to check, in this order (stop at the depth that fits medium effort)

1. **Suite.** `uv run pytest` gives 427 passed? `tests/research` gives 115?
2. **A, p-value (critical).** Recompute `simulated_p` and `p_value` on two small hand-built cases. Rerun your own 09 exploit (no-edge strategy buying at 0.95, and at 0.05 and 0.5 for the other side) with a few hundred seeds; check the false-pass rate at alpha 0.05 and 0.005 against 10's table. Check: Besag-Clifford stopping (is the p valid?), the fixed seed `SIM_SEED = 0` (can a search loop exploit a deterministic p?), ties and NaN, the 1/20,000 floor against family sizes, and the cost: can a run with thousands of bets now take too long?
3. **B, pinning (critical).** Try to get a second run in a family with a different `max_quote_age` or `costs`: renamed family, hypothesis-id spelling, a hand-appended trial, a trial with no recorded field, a crash between start and finish. Is the check inside the lock?
4. **C, D, E (important).** Try to get a `Dataset` or `Outcome` into a strategy in both modes (module global, closure, `__reduce__`, nested object, subclass). Is the data really gone from `run`'s frame before strategy code runs? Can a strategy still rewrite a past fill, or race the parent with partial fills? 10 says the parent still trusts what a child sends: decide if that is acceptable for synthetic and real research use.
5. **F, G, H, I.** Hypothesis ids with leading zeros, unicode, whitespace; the hash seed reaching the child; the new tests for the surviving mutations (could any pass without the guard working?).
6. **Mutations.** Re-run 10's table in a copy (include the no-op control, the import guard MX, and assert each pattern matched). Add at least **6 new mutations** of your own on the new code (for example: `SIM_HITS` or the stopping rule off by one, `larger of` turned into `smaller of`, the pin check outside the lock, the dry run skipped in `isolate=False`, the one-sided test flipped, a fill sent but not recorded). A surviving mutation is a finding.
7. **Windows, by reading.** You can't run it here. Read the spawn, `msvcrt.locking`, pipe `connection.wait` and `PYTHONHASHSEED` code and say what is most likely to break on the PC, so the user knows what to watch.
8. **Spot-check 6 claims** in `10-implementation-summary.md` against the code.

## Deliverables

**(a) `docs/handoff/11-review-findings.md`.** Open with a verdict: **"Ready"** (to wire to real data, after the user's choices below) or **"Fix first"**. Then findings with severity (critical = a strategy or search loop can get an answer it shouldn't, or a number is wrong; important = weakens a guard or a test; minor), evidence (`file:line`, command, output), and a suggested fix. Include the mutation table, the claims list, and what is still unknowable without real data.

**(b) `docs/handoff/agent2-prompt.md`**, only if the verdict is "Fix first". Self-contained for a cold paste, fixes in order, files Agent 2 may and may not touch (may: `src/pmscan/research/*`, `tests/research/*`, `docs/research-harness.md`, its summary; may not: `rule.py`, the golden and leak tests, `ROADMAP.md`, `AGENTS.md`), blind rules, git rules (small signed commits, push each, `--no-ff` only, no squash), the exact test count to end on, a mutation re-check of each fix, and a request for `docs/handoff/12-implementation-summary.md`. Cap about 100 lines. If "Ready", don't write it.

## Closing

Tell the user: the verdict, the number of critical and important findings, and the decisions you need from them. The user already owes these before real data: holdout shape (tail, or interleaved with 7+ embargo days), `max_quote_age` and `costs` (90 min is a placeholder), and a Windows `uv run pytest` on the PC. Don't paste backtest-style numbers anywhere; there are none.

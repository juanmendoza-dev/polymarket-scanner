# Agent 1: independent review of the research harness, then a handoff for Agent 2

You are Agent 1 (Opus, extra high thinking). Roles are in `docs/handoff/agents.md`. Another agent built `src/pmscan/research/` (merged to `main` at `7283552`, commits `b58a1db`..`484c5b5`, summary in `docs/handoff/06-research-harness-summary.md`). You did not write it, so you are the independent check. **Review it blind, decide whether it is safe to build real-data adapters on, and write the prompt Agent 2 will follow.** You do not edit `src/` or `tests/`.

## Read first

1. `AGENTS.md`, `ROADMAP.md`
2. `docs/research-harness.md`, `docs/handoff/06-research-harness-summary.md` (treat every claim as unverified until you check it)
3. `docs/hypotheses.md`, `docs/paper-test-design.md`
4. `docs/handoff/04-review-findings.md` (how an earlier review was written, and what kinds of mistakes were found)

## Hard rules

1. **Stay blind.** Never run `pmscan backtest`, `scan` or `check` for real. Don't open `data/backtest/*`, `data/paper.csv` or any weather results. This machine may have no `data/`; that's fine. No network calls outside mocked tests.
2. **Frozen things stay frozen.** `src/pmscan/weather/` (especially `rule.py`, `model.py`, `cost_per_share`) and `tests/weather/test_golden.py` and `test_leaks.py`. Confirm the research branch only added files (`git diff --name-status bc82691..7283552`).
3. **No edits to `src/` or `tests/`.** Scratch scripts and mutated copies go in your scratchpad. You may add only the two deliverable files below.
4. **Git:** small commits, short plain human-sounding messages, no AI attribution. Work on `main`, pull first. Pushing needs the `juanmendoza-dev` account; on a 403 tell the user instead of switching accounts.

## What to verify

For each item say what you checked and what you found, with `file:line` or commit references.

1. **Lookahead guard is airtight.** Try to get future data out of `View`: quotes, signals, outcomes, `open_markets`, anything reachable through object references, mutable state, iterators held across `t`, `Dataset` internals, deep-copy behaviour. Data stamped exactly at `t` counts as known: check both sides of the boundary.
2. **Holdout is really sealed.** Look for any path that returns holdout days or rows: `train_days`, `validation_days`, the harness's `visible` data, error messages, the access log, the trial log, the synthetic helpers. Check the unlock file logic and the "second use is flagged" logic. Can a strategy or a search loop reach `holdout_days` without the user's hand-made file?
3. **Trial log.** Hash chain correctness, what an attacker (or a careless loop) could still do (newest lines, truncation, two processes appending at once, clock or commit fields), and whether the Bonferroni and BH bars are computed right per family (hypothesis id up to the first dot). Recompute by hand on small cases.
4. **Costs and settlement.** Same formula as the weather `cost_per_share`; the fee `rate × p × (1 − p)` on the right side for Yes and No orders; settle-after-commit really happens after every decision; `unsettled` orders are counted; sizing and payout arithmetic on a hand-worked example.
5. **Placebo and cost curve.** The shuffle is within date and seeded; strategies are deep-copied between passes (and what the closure caveat means in practice); the cost curve re-prices the same picks, so say when that misleads. Confirm none of this feeds a verdict.
6. **Statistics.** The week-block and date bootstrap reuse the weather functions correctly; the normal-approximation p-value from the block range; one-sided direction; behaviour with tiny samples or zero variance.
7. **Mutations.** Re-run the summary's 11-mutation check from a copy (the summary lists them; keep an M0 no-op control and a guard that the pattern actually matched, because `pythonpath` puts the real `src` first). Then add **at least six new mutations** of your own that the table doesn't have, for example: `<=` vs `<` at the boundary of `t`, outcome visible one tick early, fee applied to the wrong side, holdout week boundary off by one, trial family parsing, deep copy removed, unsettled orders dropped, BH step-up off by one. Report which `tests/research` catches and which it doesn't.
8. **Docs vs code.** Spot-check at least ten claims in `docs/research-harness.md`, `docs/hypotheses.md` (H1 numbers) and `docs/paper-test-design.md` (power calculation, F11 numbers) against the code or by recomputing.
9. **Windows and Mac.** Encodings (`encoding="utf-8"`), `pathlib`, line endings, anything in the new tests that could differ across machines. Run `uv run pytest` once and report the count (expected 366). On macOS, see `AGENTS.md` if imports fail.
10. **Ready for real data?** List what must be true before the first adapter (historical resolved markets, H4 calibration study): the split to fix first, decision times per market type, what a strategy would still be able to peek at through the data layer.

## Deliverables

1. **`docs/handoff/07-research-review-findings.md`**: findings numbered R-style (`Q1`, `Q2`, ...), each with severity (critical / important / minor), evidence, and a suggested fix. Start with a verdict: **Fix first** or **Ready to build adapters**. End with the mutation table and the "still unverified" list.
2. **`docs/handoff/agent2-prompt.md`**: a self-contained, ready-to-paste prompt for Agent 2 (Opus, extra high). It must name what to fix in order (critical first), the files Agent 2 may and may not touch, the frozen weather files, the blindness rules, the git rules above, and ask for `docs/handoff/08-implementation-summary.md` with test counts and a mutation re-check. Keep it under about 150 lines.

Don't update `ROADMAP.md` or `AGENTS.md`. Agent 0 does that after reading your findings.

When done, tell the user: the verdict, the number of critical and important findings, and the one decision you need from them (if any).

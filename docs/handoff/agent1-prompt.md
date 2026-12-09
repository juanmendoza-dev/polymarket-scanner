# Agent 1: independent review of the finished harness, then a handoff for Agent 2

You are Agent 1 (Opus, extra high thinking). Agent 2 has implemented the harness fixes from your earlier review. You did not write that code, so you are the independent check. Your job: **review it blind, decide whether it is ready to unseal, and write the prompt Agent 2 will follow next.** You do not edit `src/` or `tests/` yourself.

## Read first

1. `AGENTS.md`, `README.md`
2. `docs/handoff/01-review-findings.md` (your earlier findings, F1-F18)
3. `docs/handoff/02-implementation-plan.md` (what Agent 2 was told to build)
4. `docs/handoff/03-implementation-summary.md` (what Agent 2 says it built; treat every claim as unverified until you check it)
5. `docs/next-steps.md`

The implementation commits run from `1a2c480` (pytest pythonpath) to `1cc2b76` (docs). Use `git log` and `git diff 1a2c480^..1cc2b76` to see everything.

## Hard rules

1. **Stay blind.** Don't run `pmscan backtest`, `scan` or `check` for real. Don't open `data/backtest/*` or `data/paper.csv`. If `data/cache/` exists on this machine, you may run `uv run pmscan datacheck` only, and only to test that it prints no results. No downloads, no calls to Open-Meteo or Polymarket outside mocked tests.
2. **Frozen things must still be frozen.** `rule.py` constants, `cost_per_share`, `choose`, `settle`, `sum_ok`, the numbers from `model.fit` and `bucket_probs`, the forecast and price cache layouts, `live.COLUMNS`, anything that rewrites `paper.csv`. Verify with `git diff`, don't trust the summary.
3. **No edits to `src/` or `tests/`.** Scratch scripts and mutated copies go in your scratchpad directory. You may add the two deliverable files below and nothing else.
4. Polymarket hosts may be unreachable from this network. That's expected; don't work around it.
5. **Git:** commit and push your two files in small commits, short plain human-sounding messages, no AI attribution lines. Work on `main`. Pushing needs the `juanmendoza-dev` GitHub account (`gh auth status`). If a push returns 403, tell the user instead of switching accounts or tokens. If `gh` reports an invalid token but plain `git push` works, that's fine.

## What to verify

For each item, say what you checked and what you found, with `file:line` or commit references.

1. **Frozen means frozen.** Diff `rule.py`, `model.py` (`fit` must return the same two numbers; `fit_info` is new), `forecasts.py` cache layout, `prices.py` cache layout, `live.py` (`COLUMNS`, `append_picks`, `score`). Anything that changes a bet or a probability on an unchanged sample is a finding.
2. **The golden test is honest.** Check from `git log` that `tests/fixtures/weather/golden_bets.json` was committed before any behavioural change and never regenerated. Confirm the test compares real values with sensible tolerances and would fail on a changed pick.
3. **A3 is right and complete.** The early-close filter is replaced by "closed at or before entry". Search every file for any other filter or branch that depends on an outcome (`won`, winner, `resolved_at` used as an eligibility test, anything keyed on which bucket won). The fit window must still use `resolved_at < entry` only.
4. **Blindness holds.** `datacheck` never opens a connection, never fits, never applies the rule, never prints profit, win rate, Brier, log score or a verdict. With missing data and no `--allow-incomplete`, `summary.md` must hold back **all** results and delete stale result files. Try to break this: partial caches, one missing price file, an event with no forecast.
5. **Leak tests catch leaks.** Re-run the mutation check yourself from a copy of `src/` (the plan has the script; the summary says it needed two fixes after A0, because `pythonpath` puts the real `src` first and the script silently tested unmutated code. Keep the M0 no-op control and a pattern-miss guard). Then add at least five **new** mutations of your own that the plan didn't list. Examples: the price window used at entry, `place_bets` ordering or ties, the warm-up count off by one, `daily_high` using the wrong day end, the fit using `<=` instead of `<`, outcomes leaking into `sum_ok`, a unit conversion applied twice. Report which are caught by `tests/weather/test_leaks.py` or the golden test, and which aren't.
6. **New diagnostics are correct.** Recompute by hand on small cases and compare: the cost curve and break-even, results by mid band, the 2 × mid bound, calibration bins, log score, the week-block and paired bootstraps, and the placebo (is the shuffle really within each series and station, with everything refitted?). Check that none of them feed the verdict.
7. **Engine seam is fair.** `engine_high` raises on `available_at > entry`. `common_days` really intersects before scoring, so warm-up, `n_past` and test days match across engines. Two engines with identical forecasts give identical bets. `EcmwfLag24` never uses a run newer than the previous day's allowed run.
8. **Windows.** The user also works on a Windows PC. Look for anything that would break there: file encodings (every open should say `encoding="utf-8"`), path handling (`pathlib`), shell-only commands in code or tests, line endings, case-sensitive paths, float tolerances in the golden test.
9. **Summary vs reality.** Spot-check at least ten specific claims in `03-implementation-summary.md` against the code, including the step table, the "choices and changes" list and the mutation results.
10. **Still unverified.** Re-list what nobody can know without data or a Polymarket-reachable network (F1, F2, F3, F4, F7 evidence), so the user knows what `datacheck` and the first run must answer.

Run `uv run pytest` once and report the count. If imports fail on macOS, see the note in `AGENTS.md`.

## Deliverables

Write both files, commit and push them. Don't paste them in chat.

1. **`docs/handoff/04-review-findings.md`**
   - Start with a one-line verdict: **"Ready to unseal"** or **"Fix first"**, and why.
   - Then ranked findings (critical / important / minor), each with evidence, why it matters, how to verify, and the proposed fix.
   - Then a "checked and sound" list, your new mutation results, and the unverified list.
2. **`docs/handoff/agent2-prompt.md`**: a self-contained, ready-to-paste prompt for Agent 2 (Opus, extra high). It must include:
   - the context and the same hard rules as above (frozen items, stay blind, no network, git rules)
   - the exact fixes to make, in order, small steps with a test for each and one or two commits per step, pushed each time
   - which items need a user decision and must **not** be implemented
   - how to verify at the end (full suite, the mutation check including your new mutations, golden test unchanged)
   - a required short summary file at the end, `docs/handoff/05-implementation-summary.md`
   - If you find nothing that must be fixed, say so on the first line of the prompt, list only optional hardening (new tests for the extra mutations, Windows fixes), and keep the scope small.

End your chat reply with the verdict and the two file paths. Nothing else.

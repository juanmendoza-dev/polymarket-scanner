# Handoff 01: review the weather backtest and plan how to make it more trustworthy

You are Agent 1 (Opus, extra high thinking). Your job is a **read-only review plus a plan**. You do not change `src/` or `tests/`. Agent 2 will implement your plan in a separate session, so the plan must stand on its own.

## Context

This repo (`pmscan`) has a weather edge test: do free ECMWF forecasts (via Open-Meteo) beat Polymarket's daily highest-temperature prices? It has a backtest on past markets (`uv run pmscan backtest`), then live paper trading (`check`, `score`). Read `AGENTS.md` and `README.md` first, then `docs/superpowers/specs/2026-12-07-weather-edge-test-design.md` and the matching plan in `docs/superpowers/plans/`. The code is in `src/pmscan/weather/` (`rule.py`, `backtest.py`, `model.py`, `forecasts.py`, `prices.py`, `events.py`, `stations.py`, `summary.py`, `live.py`). Tests are in `tests/` and run offline with `uv run pytest`.

The user's goal: **make the backtest more trustworthy before committing to a forecast engine.** They may later compare other engines (for example AI weather model ensembles run on rented GPUs) through the same harness, so the harness has to be fair and engine-agnostic. They have not yet seen any backtest verdict. Keep it that way for now.

## Hard rules

1. **Separate two kinds of change.** (a) *Harness validity fixes*: leaks, wrong joins, timing, resolution matching, test gaps, reporting. These are fine to propose. (b) *Rule or model changes*: anything that changes which bets get placed or what probability is computed. The rule in `rule.py` was frozen on purpose before any results. Do not propose tuning it. If you believe a rule change is truly needed, flag it as "needs user decision", and say that it would have to be a new, separately named version (v2) fixed before it sees results, never an overwrite of v1.
2. **Do not look at backtest results.** `data/` is not on this machine, and if you ever have access to `data/backtest/` or `data/paper.csv`, don't open the result files until your review is finished. If you do need to, say so in your report. Judge the code, not the outcome.
3. **No live trading, no wallet, no orders.** Read-only forever.
4. **Don't start downloads.** The forecast download is large and rate limited, and it may already be running on another machine. Don't run `pmscan backtest`, `scan` or `check` for real. Tests and small offline experiments are fine. Put scratch scripts in your scratchpad directory, not the repo.
5. **Network note:** Polymarket hosts may be unreachable from this machine's network. That's expected; don't try to work around it.
6. **Git:** work on `main`. Commit and push your deliverables in small commits with short, plain, human-sounding messages and no AI attribution lines. Pushing needs the `juanmendoza-dev` GitHub account active (`gh auth status`). If a push fails with 403, tell the user instead of switching accounts or tokens.

## What to review

Go through the code and tests against this list. For each item, say what you checked and what you found, with `file:line` references.

1. **Lookahead and leakage.** Every input to a bet must have existed at 18:00 city-local the day before. Check the forecast run selection (8+ hours old), the bias/sigma fit (only days resolved before the bet date), the entry price timestamp, the station/timezone handling and daylight-saving edges. Review the existing leak tests: do their positive controls really fail when a leak is introduced?
2. **Forecast provenance.** Is the Open-Meteo data truly the archived as-issued run, or could it be a later reanalysis or a best-estimate blend? Cite what the API endpoint actually serves.
3. **Resolution matching.** Does the code settle bets the way Polymarket resolves (station, units, rounding, the exact day window)? What happens when a station changes, a bucket is open-ended, or two events overlap?
4. **Price and execution realism.** The past prices are hourly mids. Review the cost model (mid + 2c + taker fee), the handling of missing bids, thin or stale hourly prices, and whether any bet could not have been filled at the assumed price. List the biggest sources of optimism.
5. **Model validity.** The normal(forecast + bias, sigma) fit by interval-censored MLE: check the math, the handling of bucket edges, the minimum data per city-station, shrinkage or lack of it for thin cities, and failure modes with few samples.
6. **Selection effects.** Survivorship in which city-days make it into the sample, the arch-twin dropping, the 5-95c price filter, the "largest edge" selection (winner's curse), and the sum-of-mids check.
7. **Statistics.** The date-clustered bootstrap: is the clustering unit right (shared weather across cities), is the bootstrap implemented correctly, and is the verdict table applied exactly as the spec says? Is the sample large enough to detect a plausible edge (do a rough power calculation from the code's own parameters)?
8. **Diagnostics that are missing.** For example: a placebo test (forecasts shuffled across days must give no edge), a reliability/calibration table, a comparison of the model's probabilities to the market's own implied probabilities on a proper scoring rule (Brier or log score), a holdout period reserved until the end, per-city and per-month stability, and sensitivity to the entry hour.
9. **Engine-agnostic design.** What would it take to run a different forecast source through the identical harness on identical city-days? Propose the smallest clean seam (an interface or function boundary) and how to guard fairness, so one engine can't get a different sample, cost or fitting window than another.
10. **Test and code health issues** that could hide bugs: silent exception handling, `NaN` propagation, dtype or timezone coercions, cached files that go stale, and results that depend on iteration order.

Run `uv run pytest` once to confirm the suite is green on this machine. If the `pmscan` command says "No module named pmscan", see the macOS note in `AGENTS.md`.

## Deliverables

Write these files, commit and push them. Don't paste them in chat.

1. **`docs/handoff/01-review-findings.md`**: findings ranked by how much they threaten trust in the verdict. For each: severity (critical, important, minor), `file:line` evidence, why it matters, how to verify it, the proposed fix, and whether it is a harness fix or a rule/model change. Include a section for things you checked that look sound, so Agent 2 doesn't redo them.
2. **`docs/handoff/02-implementation-plan.md`**: an ordered, small-step plan for harness fixes only, with the test to add for each step and the order to commit. List separately anything that needs a user decision.
3. **`docs/handoff/02-implement-prompt.md`**: a ready-to-paste prompt for Agent 2 (Opus, extra high). It must be self-contained: the context, the hard rules above, the plan, how to verify, and a requirement to commit and push in small steps and write a short summary of what changed at the end. Tell Agent 2 to make no rule or model changes unless the user approved them.

End your chat reply with a short summary of the top three risks and the paths of the three files. Nothing else needs to be in the chat.

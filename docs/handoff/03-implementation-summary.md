# Summary 03: harness fixes, as built

Date: 2026-12-09. Agent 2, on the Mac. Implements `docs/handoff/02-implementation-plan.md` (findings F1-F18 are in `01-review-findings.md`). Tiers A, B and C are all done. Suite: 302 tests, all offline, green.

**Still blind.** No `backtest`, `scan` or `check` was run against real data. Nothing in `data/backtest/` or `data/paper.csv` was opened. There's **no `data/cache/` on this machine**, so `datacheck` had nothing to read (it says so and exits 0). No downloads.

**Rule unchanged.** `rule.py`, `cost_per_share`, `choose`, `settle`, `sum_ok`, and the numbers `model.fit` and `bucket_probs` return are untouched. The golden snapshot (A1) was generated before any other change and never regenerated; it passed after every step. The cache layouts, `live.COLUMNS` and `paper.csv` are unchanged.

## What changed

| step | commit | what |
|---|---|---|
| A0 | `1a2c480` | `pythonpath = ["src"]` for pytest. AGENTS.md: the hidden `.pth` flag came back by itself within seconds here; `PYTHONPATH=src uv run pmscan ...` works regardless. |
| A1 | `6ebc020` | `test_golden.py` + `fixtures/weather/golden_bets.json`: two fixed worlds (°C and °F, Chicago/London/Tokyo, a station change, -6h fallback runs, a price-sum-off day, a missing price file, days with no bet, 2c and 4c sets that differ). Regenerate only with `PMSCAN_REGEN_GOLDEN=1`. |
| A2 | `4a76398` | `test_leaks.py`: its own clock (literal 18:00 and 8h), 5 cities (Chicago summer and autumn across the DST change, London BST, Tokyo, Kolkata), resolutions 5-90 min after local midnight, a +15 °C spike in each day's UTC-but-not-local hour, -6h and -12h fallback days, price points at entry+1s/+30min/+59min, boundary days one minute either side of entry. |
| A3 | `8e5a0ef` | "Closed before day ended" replaced with "closed at or before entry". Amendment note added to the old plan. **This changes the sample** (see below). |
| A4 | `62b99e9` | `forecast_status`; skips split into "forecast not downloaded" / "no run at source" and "prices not downloaded" / "no price at entry"; coverage by month; missing-data table; "Incomplete data, no verdict"; `--allow-incomplete`. |
| A5 | `4ea6186` | Events tagged with the requested series (in memory, cache files untouched); dedupe by event id; station table with a misparse flag. |
| A6 | `663c07c` | `Day.price_ts`; `price_age_min` / `max_price_age_min` in `bets.csv`, `price_age_min` in `buckets.csv`. |
| A7 | `a07a447` | `diagnostics.py`: cost curve 0-10c with break-even, results by mid band, 2 × mid bound for picks under 10c, ask − mid by band from saved `check` books and scanner `markets.parquet`. |
| A8 | `86b340b` | `pmscan datacheck`: offline, never opens a connection, never fits or applies the rule. Writes `data/datacheck.md`. |
| B1 | `dcc10a0` | Bootstrap sorts clusters; week-block range shown under the spec's range; paired week-block ranges for Brier and log score. |
| B2 | `f512d41` | Calibration tables (ours and market) and log score. |
| B3 | `b40eafe` | `model.fit_info`; `fit` is a wrapper returning the same numbers. `Scored.converged/at_bound`, `fit_ok` in `bets.csv`; non-converged and at-bound counts, \|z\| > 4 list, results by `n_past` band. |
| B4 | `b2685c7` | Placebo: highs shuffled within each series and station (seed 0), everything refitted and rerun. |
| B5 | `0d0cb0a` | Breakdowns by run used, unit, resolution source, and before/after the 2026-05-12 06Z IFS cycle change. |
| B6 | `113e677` | `check` appends Open-Meteo's newest-run init and availability times to `data/cache/checks/run_availability.jsonl`; any error is one warning line. |
| C1 | `67f98bb` | `engines.py`: `Engine` protocol, `EcmwfOpenMeteo` (wraps `load_forecast`, cache layout unchanged), `engine_high` raises `LookaheadError` if `available_at > entry`. `Day.engine`, `engine` column in bets. |
| C2 | `83af18a` | `common_days` before scoring. |
| C3 | `5f95785` | `EcmwfLag24` engine and the "same rule with a run ~24h older" section, on the common sample. |
| C4 | `ff6db95` | `summary.md` header: commit and dirty state, engine, rule constants, sample fingerprint. |
| C5 | `09ffec2` | Forecast fetch refuses replies that aren't GMT and °C (raises `RequestFailed`, so it counts as a failed download). |
| C6 | `1cc2b76` | README, AGENTS.md, `docs/next-steps.md`. |

## Choices and changes from the plan

- **A4 holds back all results, not just the verdict line.** With data missing (and no `--allow-incomplete`), `summary.md` shows the funnel, missing counts, coverage and the rule, but no profit, Brier, tables or diagnostics. It also deletes old `bets.csv`/`bets_4c.csv`/`buckets.csv` in `data/backtest/` so they can't be mistaken for this run's. Showing the numbers would give the verdict away. The CLI prints the same headline as the file.
- **A2 boundary days are X-3 and X-2 (late resolutions), not X-1.** A quick X-1 resolution one minute after X's entry is 18:01 on X-1's own target day. The old early-close filter dropped such days, so M7a/M7b were invisible until A3 landed. With X-2/X-3 the test works before and after A3. A3 adds its own test for a day that closed during its target day.
- **A2's "flip outcomes after X's entry" includes X itself.** That's what catches M8. The pick must not move; only X's own `won`/`profit` may.
- **B3: a fit that never left its start values isn't "converged".** When every past winner is far from the forecast, every likelihood is clipped at 1e-12, the surface is flat, and L-BFGS-B reports success at (0, 1.5). `converged` now also requires at least one iteration. Bias and sigma are unchanged.
- **B1 nudges the spec's range.** Sorting dates (F14) changes the date-bootstrap's Monte Carlo draw, so the lower bound that feeds the verdict moves by noise. As planned.
- **Golden tolerance:** `rel=1e-9` plus `abs=1e-12` for tiny tail probabilities. If it ever fails on the PC by tiny amounts in bias/sigma only, suspect platform float noise (Windows vs macOS numpy). Don't regenerate; look first.
- **Extra, small:** the by-city table says "descriptive only" (F9). The summary's rule text mentions the closed-at-entry skip. Each row in `buckets.csv` gains `mid`, `n_past`, `run_used`, `unit`, `source`, `cycle`.
- **The plan's mutation script needs two fixes after A0.** Without them it silently tests unmutated code. Mine (scratchpad, not in the repo) adds:
  - `-o pythonpath=$WORK/src` to the pytest call, since pyproject's `pythonpath` puts the real `src` first
  - a "PATTERN MISS" guard instead of running pytest on an unpatched copy
  - a no-op M0 control

  No pattern needed updating after C1: `load_forecast`, `daily_high` and the `score_days` filter stayed where they were.
- **Runtime.** The backtest now scores 4 times: the verdict, the placebo, and the default and lag-24 engines on the common sample. That's minutes, not hours, on ~10k city-days.

## Mutation check

Before A2, against `tests/weather/test_backtest.py` (the plan's baseline, reproduced). "passed" means not caught:

```
[M0] 9 passed   [M1] 9 passed   [M2] 9 passed   [M3] 4 passed, 5 errors   [M4] 4 passed, 5 errors
[M5] 4 failed   [M6] 4 failed   [M7a] 9 passed  [M7b] 9 passed  [M7c] 9 passed  [M7d] 9 passed
[M8] 4 failed   [M9] 4 failed, 5 errors   [M10] 2 failed   [M11] 9 passed   [M12] 9 passed
```

After all steps, against `tests/weather/test_leaks.py` (same result right after A2, after A8 and after C1):

```
[M0] 14 passed
[M1] 8 failed, 6 passed     [M2] 7 failed, 7 passed     [M3] 2 failed, 12 passed    [M4] 2 failed, 12 passed
[M5] 7 failed, 7 passed     [M6] 7 failed, 7 passed     [M7a] 5 failed, 9 passed    [M7b] 5 failed, 9 passed
[M7c] 7 failed, 7 passed    [M7d] 7 failed, 7 passed    [M8] 7 failed, 7 passed     [M9] 9 failed, 5 passed
[M10] 9 failed, 5 passed    [M11] 2 failed, 12 passed   [M12] 8 failed, 6 passed
```

Every mutation is caught by the world tests. The 5 clock spot checks never call the code, so they can't be what catches it.

## Data checks

No cache on this machine. On the PC, `uv run pmscan datacheck` prints all five numbers the plan asks for:
1. Early-close days by winning bucket: "Early closes", row "old filter dropped", next to all days.
2. Price-age shares over 1h/3h/6h: "Price age at entry".
3. Coverage by month and anything not downloaded: "Coverage by target month".
4. Resolution sources by month, and series that switched: "Resolution source". Look for `nws-cli`.
5. Forecast run used: "Forecast run used".

It also reports events whose `seriesSlug` differs from the series file they're saved in. If that's nonzero, A5 changes where those days' price files are looked up. The next `pmscan backtest` would then refetch them, which needs a network that reaches Polymarket.

## How the sample changed

- **A3:** days that closed before their local day ended are back as test days and as fit history, unless they closed at or before their own entry. Count: **unknown** (no cache here). `datacheck`'s "old filter dropped" row gives it on the PC, broken down by winning bucket.
- **A5, only if the data has these cases:** a repeated event id used to drop both copies as "duplicate city-day" and now keeps one ("duplicate id" in the funnel). An event whose payload `seriesSlug` differs from the series it was requested under is now grouped under the requested one.
- Everything else is reporting only. Skip reasons were renamed or split, so funnel rows changed names.

## Open decisions for the user (before running the backtest once)

- **U1. Price realism in the rule.** A spread by mid band instead of a flat 2c, a higher minimum mid, or a cap on price age. Any of these is a new rule (v2), written before it sees results. The cost curve and spread table will show how much this matters. They don't change v1's verdict.
- **U2. Verdict statistics.** Should the verdict use the week-block range instead of single dates, and should there be a minimum number of dates or bets? Decide **before** the run. Today the week range is shown but not used.
- **U3. Holdout.** Reserve dates for later engine or v2 comparisons (e.g. every target date from 2026-10-15 on, or every 4th week) before the first engine comparison. v1's verdict stays on all test days.
- **U4. Downloads for sensitivity.** A "one run older" check needs ~12,000 more Open-Meteo calls. Closing-line value and checking what price history really is (F3) need a network that reaches Polymarket. The lag-24 diagnostic covers part of this for free.
- **U5. Model v2 ideas.** Robust likelihood, shrinkage across cities, a rolling or seasonal window, parameter uncertainty in the predictive. Each would be a separately named v2.
- **U6. NWS CLI days.** If `datacheck` shows `nws-cli` events, their day runs 01:00-01:00 during DST. Switching their window is a harness fix that changes probabilities, so it needs an OK. Not done.
- **U7. Venue list.** Write the tradeable cities down before reading per-city numbers.
- **U8. When to unseal.** Tiers A-C are in. Run `datacheck` and settle U2, U3, U6 and U7, then tag the commit (e.g. `harness-v1`) and run `pmscan backtest` once.

## Other notes

- `gh auth status` says the `juanmendoza-dev` token in the keyring is invalid, but git pushes over HTTPS through the macOS keychain worked for every commit. If `gh` is needed later: `gh auth refresh -h github.com`.

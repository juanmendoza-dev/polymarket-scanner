# polymarket-scanner

A read-only snapshot of every open Polymarket market. It answers one question: **which kinds of markets can a small trader ($20–100 bets) actually trade, that repeat often, and that have an outside "true price" to check against?**

It measures **tradeability, not edge**. Nothing in the output says a market is profitable. It's the step before picking one niche and testing an edge (see the roadmap in the spec, §18).

No API keys, no wallet, no orders. Public read endpoints only.

## Install

Needs [uv](https://docs.astral.sh/uv/).

```
uv sync
```

## Run

```
uv run pmscan scan                      # full snapshot, ~10 min
uv run pmscan scan --limit-pages 2      # dev run, ~200 markets, a few seconds
uv run pmscan report data/<run_id>      # rebuild the report from saved raw files, no network
uv run pytest                           # tests, no network
```

Each scan writes `data/<run_id>/` (run id = UTC minute, e.g. `2026-12-08T0000Z`; two scans in the same minute are refused):

| file | what |
|---|---|
| `raw/markets.jsonl`, `raw/books.jsonl`, `raw/series.jsonl` | raw API responses |
| `raw/meta.json` | scan time + stage counts. `report` uses this scan time, so rebuilding later gives the same numbers |
| `markets.parquet` / `markets.csv` | one row per market: Gamma fields, book metrics, category, flags |
| `categories.csv`, `series.csv` | rollups |
| `summary.md` | the thing to read |

Tune thresholds in `config.toml`, then `pmscan report` the same run dir to re-rank without re-scanning. Prefilter changes only take effect on books that were fetched, so lowering a prefilter threshold needs a new scan.

`uv run python -m pmscan.record_fixtures` refreshes the test fixtures from the live API. Run it on purpose only.

## Reading `summary.md`

1. **Stage counts.** `listed → orderbook → prefiltered → books → fits bankroll`. Prefiltered = enough 24h volume or resting liquidity to be worth fetching a book. Fits bankroll = two-sided book, mid price 5–95c, spread ≤ 5c, at least $50 fillable within 2c of the best ask, and ending between 1 hour and 30 days out (all in `config.toml`).
2. **Category table.** Sorted by how many markets fit. Medians are over prefiltered markets only.
3. **Shortlist.** Top 10 series by a printed, no-hidden-weights score: fits per week × has-a-reference-price × fillable (capped at $100) ÷ spread. Categories in `report.shortlist_exclude_categories` are left out (default: 5-min/hourly crypto up-or-down, since speed edges are off the table).
4. **Example books.** For each shortlisted series: top 3 levels per side of one market, plus the first 300 chars of its resolution rules.
5. **Caveats.** It's a single snapshot. Books are thinner at some hours, so compare two runs before trusting a ranking.

Cost columns per market: `spread_cents`, `taker_fee_at_mid_per_share`, `entry_cost_cents` (half spread + one fee; the edge a hold-to-resolution strategy must beat) and `round_trip_cost_cents` (spread + two fees; for strategies that exit early).

## Weather edge test

Do free public forecasts (ECMWF via Open-Meteo) beat Polymarket's daily highest-temperature prices? One rule, fixed before any results, tested on past markets and then on live books. Read-only, same as the scanner.

```
uv run pmscan backtest      # download (cached), run the rule, write data/backtest/summary.md
uv run pmscan check         # tomorrow's markets vs live order books; appends picks to data/paper.csv
uv run pmscan score         # fills in won/lost and profit for resolved paper picks
uv run pmscan datacheck     # offline data-quality report on data/cache, no results in it (data/datacheck.md)
```

**The rule** (in `src/pmscan/weather/rule.py`, don't tune it after seeing results): at 18:00 city-local the day before, take the latest ECMWF run that started 8+ hours earlier and its forecast daily high. Model the true high as normal(forecast + bias, sigma), with bias and sigma fitted per city and station on past days that had already resolved. Price = the last hourly mid at or before 18:00. Cost = mid + 2c + taker fee. Bet $2 on the one bucket where probability minus cost is largest, if that's at least 3c and the price is 5-95c.

**First download.** About 12,000 forecast calls. Open-Meteo's free tier allows 10,000 a day (and 5,000 an hour), so the first download takes two days. Everything goes into `data/cache/`, one file per request, so stopping and rerunning resumes where it stopped and later runs are offline.

```
uv run pmscan backtest --download-only --max-forecast-calls 9700   # day 1, leaves room for check
uv run pmscan backtest --download-only                              # day 2: finishes the download
uv run pmscan datacheck                                             # data quality, no results
uv run pmscan backtest                                              # once, when ready to read the verdict
```

Run the last line only after `datacheck` looks sane and the open decisions in `docs/handoff/03-implementation-summary.md` are settled (tag the commit first, e.g. `harness-v1`). It runs the rule and prints the verdict.

If the daily limit is hit, the command says so and exits with code 3. Rerun after it resets. `--refresh-events` re-lists closed markets to add new days.

**Before reading a verdict, run `pmscan datacheck`.** It reads only the cache and never applies the rule, so it can be read first. It shows coverage by month, why city-days drop out, which bucket won on days that closed early, how old the entry prices were, how each city's markets resolve (METAR, Wunderground, NWS CLI), which station each series used, which forecast run was used, and price files with holes.

**No verdict from a partial cache.** If any forecast or price file the rule needs is missing, or a download failed, `summary.md` says "Incomplete data, no verdict" and shows no results. Rerun `pmscan backtest` to retry. If something stays missing for good, `pmscan backtest --allow-incomplete` shows the results under a warning.

**Reading `data/backtest/summary.md`.** The verdict comes first, using the table from the spec:

| Result | Meaning |
|---|---|
| 95% range above zero, also positive at 4c | Promising. Paper trade it with `check`. |
| Profit positive, range includes zero | Unclear. Paper trade only, no money. |
| Profit zero or negative | Dead. Don't tune it and rerun. |

The verdict and its inputs are exactly as the spec defines them. Next to the spec's 95% range there's a range that resamples whole weeks; it's more conservative and not used for the verdict. Then: how many city-days survived each step, what's missing from the cache, coverage by month, the numbers by month and by city (descriptive only), and the limits. The header stamps the code commit, the forecast engine, the rule's constants and a fingerprint of the sample.

Below that, **diagnostics (not part of the verdict)**:
- **Cost.** Profit per bet at 0-10c added cost (picks redone each time) and where it crosses zero; results by mid band; a bound for picks with a mid under 10c (ask can't be above 2 × mid); and, beside the curve, the real ask minus mid by band from live books saved by `check` and `scan`. Past prices are mids, and the largest-edge pick leans toward buckets where the mid understates the ask, so read the verdict against this curve, not the 2c point alone.
- **Accuracy.** Calibration tables (ours and the market's), log score, and ours-minus-market ranges for Brier and log score that resample whole weeks.
- **Fit health.** Fits that didn't converge or ended on a bound, days whose winner was more than 4 sigma off, results by how many past days the fit had.
- **Placebo.** Forecasts shuffled across dates within each city and everything rerun. It should lose about the cost; if it makes money, the harness is manufacturing profit.
- **Breakdowns** by forecast run used (primary or fallback), unit, resolution source, and before/after the ECMWF cycle change on 2026-05-12.
- **Same rule with a run ~24h older,** on the same city-days: a free check of how much the 8h run lead matters.

`bets.csv`, `bets_4c.csv` and `buckets.csv` hold the details, including each entry price's age (`price_age_min`) and `fit_ok`.

**Forecast engines.** The forecast source sits behind a small interface (`src/pmscan/weather/engines.py`), so another source (for example an AI weather model) can be run through the same harness: same city-days (`common_days`), same prices, costs, model and verdict. The harness refuses any forecast that wasn't available by entry. The default engine is the ECMWF cache above, unchanged; new engines keep their files under `data/cache/engines/<name>/`.

**`check`** only looks at markets for tomorrow (city-local). A pick logged within an hour of 18:00 local is marked `comparable` with the backtest; any other time it's logged but flagged. Each market gets at most one comparable and one non-comparable pick, and `score` only ever fills in `result`, `profit` and `scored_at`. `check` fits on the cached history, so run `backtest --refresh-events` now and then to keep it current. Each `check` also makes one request for Open-Meteo's model metadata and appends when the newest ECMWF run started and became available to `data/cache/checks/run_availability.jsonl`, to measure the real lag behind the rule's 8h.

Small differences between `check` and the backtest, on purpose: `check` prices at the ask (the backtest at mid + 2c), checks the 5-95c band on the ask (the backtest on the mid), and uses each event's own fee rate (the backtest a flat 0.01). It also falls back to an older run when the newest isn't published yet; the backtest always finds the run, since it was archived later.

**Limits.** Past prices are hourly mids, not prices you could buy at, and past depth is unknown. History is April to December 2026, with no winter. A backtest profit is not money that would have been made. Open-Meteo's free tier is for non-commercial use, so recheck its terms before trading on it.

## Docs

- Spec: `docs/superpowers/specs/2026-12-07-polymarket-scanner-design.md`. Verified API facts, metric definitions, first-run findings (§17) and the roadmap (§18).
- Plan: `docs/superpowers/plans/2026-12-07-polymarket-scanner.md`
- Weather edge test: spec `docs/superpowers/specs/2026-12-07-weather-edge-test-design.md`, plan `docs/superpowers/plans/2026-12-07-weather-edge-test.md`

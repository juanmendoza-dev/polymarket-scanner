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

## Docs

- Spec: `docs/superpowers/specs/2026-12-07-polymarket-scanner-design.md`. Verified API facts, metric definitions, first-run findings (§17) and the roadmap (§18).
- Plan: `docs/superpowers/plans/2026-12-07-polymarket-scanner.md`

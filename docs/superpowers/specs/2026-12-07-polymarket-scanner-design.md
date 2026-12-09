# Polymarket Scanner — Design Spec

Date: 2026-12-07
Status: approved direction, not built yet. Next step: write the implementation plan from this doc.

---

## 1. Why this exists

The long-term goal is a Polymarket bot that actually makes money. Constraints and context:

- **Low capital.** Bets will be roughly $20–100 each. That rules out edges that need size (big market making, large arbitrage) and *favors* thin niche markets that bigger players ignore.
- **Past pattern:** previous strategies never survived backtest → paper trading. Likely causes: overfitting (trying many ideas and keeping the best backtest), lookahead bias, ignoring fees/spread/slippage, and no structural reason for the edge to exist.
- **Earlier soccer work** (`ml-soccer-vision-model`) failed on in-play latency: broadcast streams run 5–40s behind the market. In-play/speed edges are off the table.

Before committing to one niche (current front-runner: daily weather markets), we want **data, not a hunch**, about which kinds of Polymarket markets a small trader can realistically trade in and check against an outside reference.

**The scanner answers one question:**
> Which categories/series of Polymarket markets are tradeable at my size, repeat often, and have an outside "true price" source I could compare against?

Output: a shortlist of 2–4 market types. The next project (not this one) picks one and tests for an actual edge.

## 2. Goals, non-goals, anti-goals

**Goals**
- Pull every open Polymarket market and its order book (for markets that pass a cheap prefilter).
- Compute, per market: spread, depth, cost to fill $20/$50/$100, fees, time to resolution, whether it repeats, what it resolves on.
- Roll up per category and per series into a ranked summary.
- Be re-runnable so snapshots can be compared across days.
- Be small: about a day of build work.

**Non-goals**
- No trading, no wallet, no API keys, no order placement.n
- No edge detection, no forecasting, no ML.
- No dashboard/UI. CSV/Parquet + a markdown summary is enough.
- No long-running daemon. One command = one snapshot. Scheduling is cron/launchd if wanted.

**Anti-goals (would make this a failure even if it works)**
- Growing into a big polished project that delays actually testing an edge. Cap it at ~1 day. If it's taking 3, stop and ship what exists.
- Ranking markets by "looks profitable" — the scanner must not pretend to measure edge. It measures *tradeability* and *checkability* only.
- Silently wrong numbers (e.g. misreading bid/ask ordering). A wrong spread is worse than no spread.

## 3. Approaches considered

| Approach | Trade-off | Decision |
|---|---|---|
| **A. Full snapshot scanner** (list all markets → prefilter → order books → per-category rollup) | ~5–10 min per run, one-shot, simple | **Picked.** Answers the question directly with real books. |
| B. Gamma-only scanner (use `bestBid`/`bestAsk`/`liquidityNum` from the market listing, no books) | Faster (~5 min), no depth info — can't tell if $50 fills | Rejected as the final answer, but used as the **prefilter stage** of A. |
| C. Continuous recorder (websocket, stores every tick) | Gives price dynamics, but it's the *next* project's tool and much bigger | Rejected for now. Belongs to the edge-testing phase for whichever niche wins. |

## 4. Verified API facts (checked live on 2026-12-07)

These were confirmed with real calls, not just docs. Re-verify anything marked *(unverified)*.

### Hosts
- Gamma (market metadata): `https://gamma-api.polymarket.com`
- CLOB (order books, prices, history): `https://clob.polymarket.com`
- Docs: `https://docs.polymarket.com` (OpenAPI: `/api-spec/gamma-openapi.yaml`, `/api-spec/clob-openapi.yaml`)
- All read endpoints used here are public, no auth.

### Must-know gotchas
- **Send a User-Agent header.** Python's default `urllib` UA got **HTTP 403** from `clob.polymarket.com` (`POST /books`). With `User-Agent: Mozilla/5.0 ...` it worked. Gamma accepted the default UA but set it everywhere anyway.
- **`clobTokenIds`, `outcomes`, `outcomePrices` are JSON-encoded strings**, e.g. `'["Yes", "No"]'`. Must `json.loads` them. Token order matches outcome order.
- **Order book sort order:** `bids` are sorted **ascending** by price (best bid = **last** element); `asks` are sorted **descending** (best ask = **last** element). Do not assume `[0]` is best. Safer: compute `max(bids)` / `min(asks)` explicitly.
- Prices and sizes in books are **strings** (`{"price": "0.55", "size": "141.59"}`). Size is in **shares**; 1 share pays $1 if it wins.
- `bestBid` / `bestAsk` in Gamma can be **null** (empty side of book).
- Gamma responses contain non-ASCII (°, ≥, emoji). Always decode as UTF-8 (Windows default cp1252 crashed).
- `limit` is capped at **100** on both `/markets` (asked 1000, got 100) and `/markets/keyset`.

### Scale
- **~113,500 open markets** (`/markets/keyset?closed=false`, 1,136 pages of 100). Sequential listing took **277 s (~4.6 min)**.
- Most of those are likely dead/illiquid; the prefilter (section 7) exists so we only fetch books for a fraction.

### Gamma endpoints
- `GET /markets/keyset?limit=100&closed=false[&after_cursor=...]` → `{"markets": [...], "next_cursor": "..."}`. `next_cursor` is absent on the last page. Passing `offset` here → 422. Supports `order`, `ascending`, `tag_id[]`, `tag_slug`.
- `GET /markets?limit=100&offset=N&closed=false` — offset style; supports `liquidity_num_min`, `volume_num_min`, `end_date_min/max`, `tag_id`. Deep-offset behavior *(unverified)*.
- `GET /events?slug=...`, `GET /events/keyset` — events nest their `markets[]`, carry `tags[]`, `series[]`, `seriesSlug`, `negRisk`.
- `GET /series?slug=...` → `recurrence` (e.g. `"daily"`), `events[]`.
- `GET /tags`, `GET /public-search?q=...&limit_per_type=N`.

**Market fields we use** (sample types confirmed live):

| Field | Type | Notes |
|---|---|---|
| `id`, `conditionId`, `slug`, `question` | str | |
| `groupItemTitle` | str | bucket label inside a multi-outcome event, e.g. `"46-47°F"` |
| `clobTokenIds`, `outcomes`, `outcomePrices` | JSON str | parse |
| `bestBid`, `bestAsk`, `spread`, `lastTradePrice` | float/null | Gamma's cached view; books are authoritative |
| `volume24hr`, `volume1wk`, `volumeNum`, `liquidityNum` | float | |
| `orderMinSize` | int | e.g. `5` shares |
| `orderPriceMinTickSize` | float | e.g. `0.001` or `0.01` |
| `feesEnabled` | bool | |
| `feeSchedule` | dict | e.g. `{"exponent": 1, "rate": 0.01, "takerOnly": true, "rebateRate": 0.25}` |
| `rewardsMinSize`, `rewardsMaxSpread` | num | liquidity-reward eligibility (max spread is in cents) |
| `startDate`, `endDate` | ISO str | `endDate` ≈ when trading stops, not necessarily resolution |
| `acceptingOrders`, `enableOrderBook`, `active`, `closed`, `restricted` | bool | |
| `resolutionSource`, `description` | str | `resolutionSource` is often empty; the rules live in `description` |
| `negRisk` | bool | multi-outcome grouped market |
| `events` | list | `events[0]` gives `title`, `slug`, `seriesSlug`, `tags` |
| `category` | str | often empty — use event tags instead |

### CLOB endpoints
- `GET /book?token_id=...` → `{market, asset_id, timestamp, hash, bids, asks, min_order_size, tick_size, neg_risk, last_trade_price, version}`.
- `POST /books` body `[{"token_id": "..."}, ...]` → list of the same objects. 22 tokens worked; **max batch size undocumented** — start at 100, halve on error.
- `GET /prices-history?market=<token_id>&interval=max&fidelity=60` → `{"history": [{"t": unix_seconds, "p": float}, ...]}`. `interval` ∈ `max, all, 1m, 1w, 1d, 6h, 1h`; `fidelity` = minutes per point.
- `POST /batch-prices-history` body `{"markets": [ids ≤ 20], "start_ts", "end_ts", "interval", "fidelity"}`.

### Rate limits (Cloudflare, per IP, sliding 10 s window; excess is throttled/queued, not hard-rejected)
- Gamma: `/markets` 300/10s, `/events` 500/10s, combined listing 900/10s, `/tags` 200/10s.
- CLOB: `/book` 1,500/10s, `/books` 500/10s, `/prices-history` 1,000/10s.
- Global: 15,000/10s.
- Plan: cap at ~50% of each limit with a simple async semaphore + token bucket.

### Fees (taker only; makers pay 0)
- `fee = shares × rate × p × (1 − p)` with `p` = share price. Peaks at p = 0.50.
- Rates by category: Weather 0.01, Culture 0.01, Economics 0.01, Mentions 0.01, Crypto (non 5/15-min) 0.01, Politics non-elections 0.01, Geopolitics 0; Sports 0.05, Finance 0.05, Tech 0.05, Elections 0.05, Combos 0.05, Other 0.05, Crypto 5/15-min up/down 0.05.
- **Use the market's own `feeSchedule.rate`**, not the table, when present. How `exponent` enters the formula is *(unverified)* — assume `(p(1−p))^exponent` and flag any market with `exponent != 1`.

### Geography (affects trading later, not this read-only scanner)
- The international Polymarket API lists the **US as close-only** for trading. Read-only data endpoints worked fine from here.
- Polymarket US is a separate product with separate docs (`https://docs.polymarket.us`) and possibly different markets. **Before any real-money step, confirm which venue you can legally use (18+, allowed jurisdiction).** Not a blocker for this scanner.

### Confirmed example: daily weather markets exist
- Event: "Highest temperature in Chicago on December 8?" — series `chicago-daily-weather`, `recurrence: daily`. Others seen: Chengdu, Shanghai, Toronto, Tokyo.
- 11 buckets per event (`"37°F or below"`, `"38-39°F"`, …, `"56°F or higher"`), each its own Yes/No market. ~$650–1,600 `liquidityNum` per bucket.
- Resolves on the highest temperature in routine METAR reports at **KORD** (O'Hare), `resolutionSource` = an aviationweather.gov METAR URL. SPECI reports don't count.
- Fee rate 0.01, tick 0.001, min size 5 shares, rewards min size 20 / max spread 4.5c.
- Live book on the 46-47°F bucket: best bid 0.51 (6 shares), next 0.50 (146); best ask 0.55 (142), next 0.57 (32). So ~4c spread, about $75 fillable at the best ask.

## 5. Architecture

Python 3.11+, managed with `uv` (same as `ml-soccer-vision-model`).

```
polymarket-scanner/
  pyproject.toml
  README.md                     # how to run (short)
  config.toml                   # thresholds, bet sizes, concurrency
  src/pmscan/
    __init__.py
    http.py                     # shared async client: UA header, retries, rate limiting
    gamma.py                    # list markets (keyset pagination), fetch series
    clob.py                     # batched order books, optional price history
    parse.py                    # raw JSON -> typed MarketRow (JSON-string fields, nulls)
    metrics.py                  # spread, depth, fill cost, fees, time-to-resolve (pure functions)
    classify.py                 # category + reference-source tagging (rules table)
    filters.py                  # prefilter + "fits small bankroll" filter
    report.py                   # per-category/per-series rollups, markdown summary
    cli.py                      # `pmscan scan`, `pmscan report`
  tests/
    fixtures/                   # recorded JSON: a markets page, a weather event, books (incl. empty side)
    test_parse.py
    test_metrics.py
    test_classify.py
    test_filters.py
    test_report.py
  data/                         # gitignored; snapshots land here
  docs/superpowers/specs/       # this file
```

**Libraries:** `httpx` (async HTTP), `pandas` + `pyarrow` (tables/Parquet), `tomllib` (stdlib config), `pytest`. Nothing else unless needed.

**Rules:**
- `metrics.py`, `classify.py`, `filters.py`, `parse.py` are pure functions — no network. That keeps them testable with fixtures.
- Only `http.py`, `gamma.py`, `clob.py` touch the network.

## 6. Pipeline

One `pmscan scan` run:

1. **List** all open markets via `/markets/keyset?limit=100&closed=false`, following `next_cursor`. Save the raw pages to `data/<run_id>/raw/markets.jsonl` (useful for re-processing without re-downloading). ~5 min.
   - Builder option: benchmark `/events/keyset` (nested markets) against the market listing; use whichever is faster, but output the same rows.
2. **Parse** each market into a `MarketRow` (section 8). Skip markets with `enableOrderBook == false` or `acceptingOrders == false` but **count** them in the summary.
   - **Series:** fetch each unique `seriesSlug` once via `GET /series?slug=...` and save to `data/<run_id>/raw/series.jsonl`. This gives `series_recurrence` and keeps `pmscan report` fully offline.
3. **Prefilter** (cheap, Gamma fields only). A market goes to stage 4 only if:
   - `volume24hr ≥ prefilter.min_volume_24h` (default **$50**) **or** `liquidityNum ≥ prefilter.min_liquidity` (default **$200**)
   - `endDate` is in the future
   - Record how many pass. If >20k, raise thresholds in config. Don't fetch books for everything.
4. **Books:** for every token of every prefiltered market (both Yes and No), `POST /books` in batches (start 100). Save raw responses to `data/<run_id>/raw/books.jsonl`.
5. **Metrics** per market (section 9), using the **Yes** token book as primary. Also compute the No side's buy cost (needed for "bet against" fills).
6. **Classify** category + reference source (section 10).
7. **Write** `data/<run_id>/markets.parquet` and `markets.csv` (one row per market, all fields + metrics).
8. **Report** (section 11): `data/<run_id>/summary.md` + `categories.csv` + `series.csv`.

`run_id` = UTC timestamp like `2026-12-08T1430Z`.

**Optional stage 9 (flag `--history`):** for markets in the top-ranked series only, pull `prices-history` (`interval=max`, `fidelity=60`) for the last ~30 *closed* events of each series (`closed=true` + series filter). It's useful for seeing how prices move into resolution. Keep it off by default.

**Expected runtime:** ~5 min listing + 1–3 min books (depends on prefilter count) ≈ **6–10 min**. The earlier "about a minute for the listing" estimate was wrong; it's ~4.6 min sequential.

## 7. Config (`config.toml`)

```toml
[bankroll]
bet_sizes_usd = [20, 50, 100]      # fill-cost computed for each
max_slippage_cents = 2.0           # "fillable" = avg fill within this many cents of best price

[prefilter]
min_volume_24h = 50
min_liquidity = 200

[fit]                              # "fits a small bankroll"
max_spread_cents = 5.0             # 3.0 would reject the live Chicago weather sample (4c spread)
min_fillable_usd = 50              # at max_slippage_cents, on the buy side
min_hours_to_end = 1
max_days_to_end = 30               # capital not locked up for months

[http]
max_concurrency = 8
books_batch_size = 100
gamma_rps_cap = 15                 # ~50% of 300/10s
clob_rps_cap = 25                  # ~50% of 500/10s for /books
retries = 4
backoff_base_s = 1.0
user_agent = "Mozilla/5.0 (pmscan research scanner)"
```

Defaults are starting guesses, meant to be tuned after the first run.

## 8. Row schema (`markets.parquet`)

Identity and grouping:
`run_id, market_id, condition_id, slug, question, group_item_title, event_id, event_slug, event_title, series_slug, series_recurrence, neg_risk, tags (list[str]), category (derived), reference_source (derived)`

Timing:
`start_date, end_date, hours_to_end, created_at`

Gamma stats:
`volume_24h, volume_1wk, volume_total, liquidity, gamma_best_bid, gamma_best_ask, gamma_spread, last_trade_price, outcome_prices (list[float])`

Trading params:
`tick_size, min_order_size, fees_enabled, fee_rate, fee_exponent, rewards_min_size, rewards_max_spread`

Book metrics (Yes token, from the CLOB):
`book_ts, best_bid, best_ask, mid, spread_cents, bid_depth_shares_2c, ask_depth_shares_2c, ask_depth_usd_2c, fill_cost_<N>_avg_price, fill_cost_<N>_slippage_cents` (for each N in `bet_sizes_usd`), `fillable_usd_at_max_slippage, taker_fee_at_mid_per_share, round_trip_cost_cents`

No side (buy-No fills):
`no_best_ask, no_fillable_usd_at_max_slippage`

Flags:
`passed_prefilter, fits_bankroll, book_empty_side, fee_exponent_unexpected, notes`

## 9. Metric definitions (exact)

All prices are in dollars per share (0–1). "Cents" = price × 100.

- **best_bid** = max bid price; **best_ask** = min ask price (don't rely on list order).
- **mid** = (best_bid + best_ask)/2. If either side is empty → mid = null, `book_empty_side = true`.
- **spread_cents** = (best_ask − best_bid) × 100.
- **ask_depth_shares_2c** = sum of ask sizes with price ≤ best_ask + 0.02. Same idea for bids (≥ best_bid − 0.02). **ask_depth_usd_2c** = Σ price × size over those levels.
- **fill_cost for $N:** walk asks from best upward, buying until $N is spent (partial last level). Output avg price paid and **slippage_cents** = (avg_price − best_ask) × 100. If the book runs out before $N, set the fields to null and mark `notes += "insufficient depth for $N"`.
- **fillable_usd_at_max_slippage** = the largest $ amount whose avg fill price stays within `max_slippage_cents` of best_ask. Compute it by walking the book, not by search.
- **taker_fee_at_mid_per_share** = fee_rate × (mid × (1 − mid))^fee_exponent.
- **round_trip_cost_cents** = spread_cents + 2 × taker_fee_at_mid_per_share × 100. This is the rough cost of buying at the ask and selling at the bid as a taker. It is **the minimum edge a strategy must beat if it exits before resolution**. For hold-to-resolution, the cost is half the spread plus one fee. Report both: `entry_cost_cents = spread_cents/2 + fee×100`.
- **hours_to_end** = (end_date − scan time) in hours.
- **fits_bankroll** = `passed_prefilter` AND both book sides non-empty AND `spread_cents ≤ fit.max_spread_cents` AND `fillable_usd_at_max_slippage ≥ fit.min_fillable_usd` AND `fit.min_hours_to_end ≤ hours_to_end ≤ fit.max_days_to_end × 24`.
- Multi-outcome events (weather buckets, `negRisk`) are scored **per bucket market**, then rolled up by event/series. Don't merge buckets into one row.

Unit tests must cover:
- Book ordering is reversed from intuition (asks descending, bids ascending), so tests must use the real sort order from the fixtures.
- One side of the book is empty.
- Book depth is less than $N.
- Tick sizes of 0.001 and 0.01.
- The fee at p = 0.5 versus p = 0.05.

## 10. Classification

**category:** derived from the event `tags[].slug`/`label` via a rules table in `classify.py`, first match wins, ordered most specific first:

| category | match on tag slugs / title keywords (case-insensitive) |
|---|---|
| weather-daily-temp | series slug ends in `-daily-weather` or title starts with "Highest temperature in" |
| weather-other | tag `weather`, `climate` |
| sports-soccer | `soccer`, `epl`, `la-liga`, `ucl`, `mls`, `serie-a`, `bundesliga`, … |
| sports-other | `sports`, `nba`, `nfl`, `mlb`, `nhl`, `tennis`, `mma`, `esports`, … |
| crypto-shortterm | title contains "Up or Down" + a 5/15-min/hourly pattern |
| crypto | `crypto`, `bitcoin`, `ethereum`, `solana` |
| economics | `economy`, `fed`, `cpi`, `jobs`, `inflation`, `rates` |
| finance | `stocks`, `finance`, `earnings`, `ipo` |
| mentions | `mentions` (what someone will say) |
| politics-elections | `elections` |
| politics | `politics` |
| geopolitics | `geopolitics`, `world` |
| culture | `culture`, `pop-culture`, `movies`, `music`, `awards` |
| tech | `tech`, `ai` |
| other | fallback |

The builder should print the 50 most common tag slugs from the first real run and adjust the table. **Expected: this table will need tuning once.**

**reference_source** is the outside "true price" we could compare against. It's a static mapping from category, plus resolution-source sniffing:

| category | reference_source | notes |
|---|---|---|
| weather-daily-temp | `nws/ecmwf forecasts + METAR station` | resolution station parsed from description (e.g. `KORD`) → store in `notes` |
| sports-* | `sharp sportsbook odds (Pinnacle)` | |
| crypto, crypto-shortterm | `exchange spot/options prices` | |
| economics | `Kalshi / consensus forecasts / CME FedWatch` | |
| finance | `market prices / options` | |
| everything else | `none` | |

Also set `reference_source = "kalshi?"` as a hint when the question text looks like a standard Kalshi-style market (economics, weather, some politics). It's only a hint; checking the actual overlap is out of scope.

## 11. Report (`summary.md` + CSVs)

**categories.csv**, one row per category:
`n_markets_open, n_prefiltered, n_fits_bankroll, pct_fits, median_spread_cents, p25_spread_cents, median_fillable_usd, median_volume_24h, sum_volume_24h, median_hours_to_end, fee_rate_mode, reference_source, n_series_daily, n_series_weekly`

**series.csv**, one row per `series_slug` (only series with ≥1 prefiltered market):
`series_slug, recurrence, category, n_open_markets, n_fits_bankroll, median_spread_cents, median_fillable_usd, median_volume_24h, fee_rate, resolution_source_example`

**summary.md** contains:
1. Run header: run_id, duration, market counts at each stage (listed → orderbook-enabled → prefiltered → books fetched → fits bankroll).
2. Category table sorted by `n_fits_bankroll` descending.
3. **Shortlist:** the top 10 series ranked by a transparent score. No hidden weights, and the score formula is printed in the report:
   `score = n_fits_bankroll_per_week × (1 if reference_source != "none" else 0) × min(1, median_fillable_usd / 100) / max(1, median_spread_cents)`
   `n_fits_bankroll_per_week = (n_fits_bankroll / n_open_events) × events_per_week`, where `n_open_events` = distinct open events in the series this snapshot and `events_per_week` = {hourly: 168, daily: 7, weekly: 1, monthly: 0.25}. Any other/missing recurrence → `n_fits_bankroll_per_week = n_fits_bankroll` (the open count).
4. For each shortlisted series, show one example market with its live book: the top 3 levels on each side, plus the resolution text (first 300 chars).
5. A "Caveats" footer: this measures tradeability only, not edge; it's a single snapshot; and the Gamma tags are imperfect.

Sketch of summary.md:

```
# Scan 2026-12-08T1430Z  (7m 42s)
listed 113,503 → orderbook 98,210 → prefiltered 6,412 → books 6,412 → fits bankroll 1,034

| category            | fits | median spread | median fillable $ | vol24h med | fee  | reference |
|---------------------|-----:|--------------:|------------------:|-----------:|-----:|-----------|
| weather-daily-temp  |  310 |         2.9c  |              $85  |      $410  | 0.01 | forecasts+METAR |
| sports-soccer       |  ... |

## Shortlist
1. chicago-daily-weather — score 12.4 — daily, 11 buckets, ...
```

(These numbers are illustrative, not real.)

## 12. CLI

```
uv run pmscan scan [--config config.toml] [--out data/] [--history] [--limit-pages N]
uv run pmscan report data/<run_id>          # rebuild summary from saved raw files, no network
uv run pmscan compare data/<run_a> data/<run_b>   # optional: spread/depth drift per series
```

- `--limit-pages N` makes a dev run fast. For example, `--limit-pages 5` processes about 500 markets.
- `report` must work entirely from `raw/` + config, so you can tune thresholds and re-rank without re-scanning.
- `compare` is a nice-to-have. Build it last, and only if time allows.

## 13. Error handling

Handle only what actually happens:
- 429/5xx/timeouts → retry with exponential backoff (`retries`, `backoff_base_s`). After the final failure, log the batch and skip it. Count skips in the summary.
- 403 from the CLOB → almost certainly a missing UA. Fail loudly with that hint and don't retry.
- `/books` error on a large batch → halve the batch size and retry once. If that works, keep the smaller size for the rest of the run.
- Null/missing fields in Gamma → keep the row, set the metric to null, and add a note. Never crash the run on one bad market.

## 14. Testing

- `pytest`, no network in tests. Fixtures are **recorded real responses**: one keyset page, the Chicago weather event, ~5 books (including one with an empty bid side and one thin enough that $100 can't fill), and one `/series` response.
- Add a recording helper: `uv run python -m pmscan.record_fixtures` refreshes them on purpose, never automatically.
- Test the metric math against hand-computed values (section 9 list).
- One `--limit-pages 2` smoke run against the live API before calling the build done. Check by eye that the numbers for one weather bucket match the Polymarket website.

## 15. Build order (one commit each, push each)

1. Scaffold: `pyproject.toml` (uv), package skeleton, `.gitignore` (`data/`, `.venv/`), `config.toml`.
2. `http.py`: client with UA, rate limiting, retries.
3. `gamma.py`: keyset listing + raw save. Add `--limit-pages`.
4. Record fixtures.
5. `parse.py` + tests.
6. `metrics.py` + tests (the most important module).
7. `clob.py`: batched books + raw save.
8. `classify.py` + tests.
9. `filters.py` + tests.
10. `report.py` + tests.
11. `cli.py`: wire up `scan` / `report`.
12. First full live run. Tune the classify table and prefilter thresholds, commit the config changes.
13. Fix whatever the first run exposes (expect at least one bug commit).
14. README: how to run it and how to read the summary.
15. Optional: `--history`, `compare`.

## 16. Picking this up on the Mac

1. `git clone` the repo (after it's pushed to GitHub, see below).
2. Install uv: `curl -LsSf https://astral.sh/uv/install.sh | sh`.
3. `uv sync` once the scaffold exists.
4. Ask Claude to "write the implementation plan from `docs/superpowers/specs/2026-12-07-polymarket-scanner-design.md`", then build.
5. Mac-specific notes:
   - UTF-8 is the default on macOS, so the cp1252 crash won't happen there. Keep `encoding="utf-8"` explicit anyway.
   - For scheduled snapshots later, use `launchd` or `cron`.

## 17. Left to the builder — results from the first full run (2026-12-08T0000Z)

- **Tags:** listed markets' `events[0]` carries **no tags**. `/markets/keyset?include_tag=true` puts `tags[]` on every market — the scanner uses that.
- **Books are mirrored:** a No token's book is the Yes book flipped (No ask = 1 − Yes bid). Fetching both is redundant but harmless.
- `/events/keyset` benchmark: skipped. `/markets/keyset` listed 118,699 markets; the whole scan took ~10 min, inside the estimate.
- `/books` batch size 100 worked for all ~106k tokens, 0 skipped. Concurrency 8 / rate caps were fine.
- Tag→category table: tuned once (college-football tags). Only ~100 markets land in `other`.
- **Fee exponent:** 1 of 118,699 markets had `exponent = 2` (`xrp-updown-5m-*`, rate 0.25). Still **unverified against the Polymarket UI** — check one before trusting fee numbers on those markets.
- Tuning added after the first run (config defaults updated):
  - `prefilter.min_liquidity` 200 → **1000**: 200 let 53k markets through, mostly dead props with resting orders. 1000 → ~33k, keeps ~93% of fits.
  - `fit.min_mid = 0.05`, `fit.max_mid = 0.95`: longshots at ~1c showed tiny cent spreads and huge fillable $, and were ~20% of all fits.
  - `report.shortlist_exclude_categories = ["crypto-shortterm"]`: 5-min/hourly up-or-down series filled the whole top 10; speed edges are off the table (§1). They stay in `categories.csv` / `series.csv`.
  - Score recurrences extended: `5m: 2016, 15m: 672, 4h: 42, annual: 1/52` events/week.
- **First read on weather (single snapshot):** mid-priced daily-temp buckets have ~4c median spread and ~$45 median fillable within 2c — fine at $20, borderline at $50. Best weather series ranked 24th of 865. Sports leagues (soccer, NHL, NFL) and crypto price-target series lead the shortlist.

## 18. Roadmap — what comes after the scanner (not in scope here)

The scanner only says what's *tradeable and checkable*. It never says what's profitable. Everything after it is about testing one edge honestly.

**Phase 0 — Eligibility gate (do this before Phase 2, ideally now).** ~30 min.
- Confirm which venue you can legally trade on (international Polymarket lists the US as close-only; Polymarket US is a separate product).
- Confirm that venue actually lists the shortlisted market types (e.g. daily weather). If it doesn't, the shortlist is moot. Re-scope before building anything else.

**Phase 1 — Scanner (this spec).** ~1 day.
- Output: shortlist of 2–4 market types. Run it at least twice (different times of day) before trusting it.

**Phase 2 — Pick one niche, declare one hypothesis.**
- Pick the top shortlist entry. Write the edge down *before* collecting data, in one sentence, with the entry rule and the cost it must beat.
- Example (weather): "Ensemble forecasts for the resolution station imply a probability per temperature bucket. When the market's ask is below that probability by more than `entry_cost_cents` (half spread + one taker fee), buy it and hold to resolution."
- Also write down the **kill criteria** up front, e.g. "if closing-line value is ≤ 0 after N = 100 trades, the niche is dead." When it's hit, move to the next shortlist item — don't tweak the rule.

**Phase 3 — Recorder (2–4 weeks).**
- Every few minutes for that niche only: Polymarket books/prices, the reference source *as it stood at that moment* (e.g. NWS/ECMWF forecasts for the station), and the final outcome (e.g. METAR high).
- Shortcut worth trying first: Polymarket `prices-history` for closed events + archived historical forecasts. Only valid if the forecasts are **as-issued at that time**, not later reanalysis — otherwise it's lookahead bias, the thing that killed earlier strategies.

**Phase 4 — Backtest the one rule.**
- Include spread, taker fees, and fills walked against recorded books (not mid prices).
- Primary metric: **closing-line value** (did the price move toward you after entry?). It's less noisy than P&L at small sample sizes. P&L secondary.
- Apply the pre-declared kill criteria. No parameter sweeps.

**Phase 5 — Paper trade, then small real money.**
- Paper trade the identical rule live for 2–4 weeks. If it tracks the backtest, go live at $20 bets, scale only if CLV holds.
- Only if Phase 0 confirmed eligibility (age 18+, allowed jurisdiction, venue).

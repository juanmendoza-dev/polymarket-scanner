# Polymarket Scanner Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A one-shot, read-only CLI (`pmscan scan` / `pmscan report`) that snapshots every open Polymarket market, fetches order books for the liquid ones, and writes a per-category / per-series tradeability report with a shortlist.

**Architecture:** Network code (`http`, `gamma`, `clob`) only fetches and saves raw JSONL under `data/<run_id>/raw/`. A single pure-ish `build(run_dir, cfg)` turns raw files + `meta.json` into rows, metrics and reports. `scan` = fetch raw, then call `build`. `report` = call `build` on an existing run dir, no network.

**Tech Stack:** Python ≥3.11 (3.13 installed), `uv`, `httpx` (async), `pandas` + `pyarrow`, stdlib `tomllib`/`argparse`/`decimal`, `pytest` with anyio's bundled plugin.

**Spec:** `docs/superpowers/specs/2026-12-07-polymarket-scanner-design.md` (read it — sections 4, 8, 9, 11 hold the exact field names, metric definitions and report columns this plan refers to).

## Global Constraints

- Read-only. No auth, no wallet, no order placement.
- Every HTTP request sends `User-Agent` from `config.toml [http].user_agent`. 403 from `clob.polymarket.com` → raise `ClobForbidden` with the hint "missing/blocked User-Agent", no retry.
- Every `open()` / `read_text` / `write_text` / `to_csv` passes `encoding="utf-8"`. CLI calls `sys.stdout.reconfigure(encoding="utf-8")` first (Windows console is cp1252; `°F` crashes it).
- `run_id` format `%Y-%m-%dT%H%MZ` UTC, e.g. `2026-12-08T1430Z` (no colons — Windows paths).
- Scan time is written once to `raw/meta.json` as `scan_time` (ISO UTC). `build`/`report` use it for `hours_to_end` and all time filters — **never `datetime.now()`**.
- `clobTokenIds`, `outcomes`, `outcomePrices` are JSON strings → `json.loads`. Primary token = `token_ids[0]` (outcome `outcomes[0]`, stored as `primary_outcome`); "No side" = `token_ids[1]`. Never assume outcome is literally "Yes".
- All price math in `metrics.py` uses `decimal.Decimal` built from the API's price/size **strings**. Float inputs (fee rate, config values) enter as `Decimal(str(x))`, never `Decimal(x)`. Convert to `float` only in the returned dict.
- Best bid = `max(bid prices)`, best ask = `min(ask prices)`. Never index `[0]`/`[-1]`.
- `$N` bet sizes are notional (price × shares). Fees are reported separately, never folded into fill cost.
- `/books` responses are matched to requests by `asset_id`, never by list position.
- Markets are deduped by `id` while listing (keyset pages can shift during a ~5 min crawl).
- Dependencies: `httpx`, `pandas`, `pyarrow` runtime; `pytest` dev. Nothing else. Async tests use `@pytest.mark.anyio` + an `anyio_backend` fixture returning `"asyncio"` in `tests/conftest.py` (anyio ships with httpx). HTTP tests use `httpx.MockTransport` — no network in tests.
- Config defaults exactly as spec §7 (note `max_spread_cents = 5.0`).
- Commits: one per task (more if a fix comes up), pushed immediately, casual human wording, no `feat:` prefixes, no AI trailers, signing left on.

## Review Focus

1. **Non-Yes/No outcomes** (sports: `["Lakers","Celtics"]`) → metrics use `token_ids[0]`, `primary_outcome == "Lakers"`. Test in Task 5.
2. **`report` rebuilt days after `scan`** → `hours_to_end` and `fits_bankroll` identical to scan-time values. Test in Task 10.
3. **`/books` batch returns tokens reordered or missing one** → books keyed by `asset_id`; missing token → null metrics + note `"no book"`, run continues. Tests in Tasks 4, 6 and 10.
4. **Same market id on two keyset pages** → appears once in rows. Test in Task 3.
5. **Non-ASCII (`°F`, `≥`) in CSV/MD output** → files round-trip as UTF-8. Test in Task 9.

---

## File Map

```
pyproject.toml, config.toml, .gitignore, README.md
src/pmscan/
  __init__.py
  config.py        load_config
  rawio.py         append_jsonl / read_jsonl / write_json / read_json
  http.py          Http client: UA, per-host token bucket, semaphore, retries
  gamma.py         list_markets (keyset), fetch_series
  clob.py          fetch_books (batched, halving)
  record_fixtures.py
  parse.py         MarketRow + parse_market
  metrics.py       Decimal book math, book_metrics
  classify.py      categorize, reference_source, kalshi_hint, top_tags
  filters.py       hours_to_end, passes_prefilter, fits_bankroll
  pipeline.py      scan (async orchestration), build (raw -> DataFrame)
  report.py        category/series tables, score, write_report
  cli.py           argparse: scan, report
tests/conftest.py, tests/fixtures/*.json, tests/test_*.py
```

---

### Task 1: Scaffold + config

**Files:**
- Create: `pyproject.toml`, `config.toml`, `src/pmscan/__init__.py`, `src/pmscan/config.py`, `tests/conftest.py`, `tests/test_config.py`
- Modify: `.gitignore` (add `data/`, `.venv/`, `__pycache__/`, `.pytest_cache/` if missing)

**Interfaces:**
- Produces: `load_config(path: Path | str = "config.toml") -> dict` (plain `tomllib` dict, sections `bankroll`, `prefilter`, `fit`, `http`).

- [ ] **Step 1:** `pyproject.toml`: project `pmscan`, `requires-python = ">=3.11"`, deps `httpx>=0.27`, `pandas>=2.2`, `pyarrow>=15`; `[dependency-groups] dev = ["pytest>=8"]`; `[project.scripts] pmscan = "pmscan.cli:main"`; hatchling build with `packages = ["src/pmscan"]`; `[tool.pytest.ini_options] testpaths = ["tests"]`. `config.toml` = spec §7 verbatim (with `max_spread_cents = 5.0`). `tests/conftest.py` defines `anyio_backend` fixture → `"asyncio"` and a `load_fixture(name) -> dict|list` helper loading `tests/fixtures/<name>` as UTF-8 JSON.
- [ ] **Step 2: Write the failing test** `tests/test_config.py::test_defaults_load`: `cfg = load_config("config.toml")`; assert `cfg["bankroll"]["bet_sizes_usd"] == [20, 50, 100]`, `cfg["fit"]["max_spread_cents"] == 5.0`, `cfg["http"]["books_batch_size"] == 100`, `cfg["http"]["user_agent"].startswith("Mozilla/5.0")`.
- [ ] **Step 3:** Run `uv sync` then `uv run pytest tests/test_config.py -v` → FAIL (`ImportError`).
- [ ] **Step 4:** Implement `load_config` (open in `"rb"`, `tomllib.load`).
- [ ] **Step 5:** `uv run pytest -v` → PASS. Commit `uv.lock` too: `git commit -m "scaffold the project, uv + config"` and push.

---

### Task 2: HTTP client

**Files:**
- Create: `src/pmscan/http.py`, `tests/test_http.py`

**Interfaces:**
- Consumes: `cfg["http"]` dict.
- Produces:
  - `GAMMA = "https://gamma-api.polymarket.com"`, `CLOB = "https://clob.polymarket.com"`
  - `class ClobForbidden(Exception)`, `class RequestFailed(Exception)` (carries `status: int | None`)
  - `class Http:` `__init__(self, cfg_http: dict, transport: httpx.AsyncBaseTransport | None = None)`; `async get_json(url: str, params: dict | None = None) -> Any`; `async post_json(url: str, body: Any) -> Any`; `async aclose()`; async context manager.
  - Per-host token bucket: gamma host capped at `gamma_rps_cap`, clob host at `clob_rps_cap`; global `asyncio.Semaphore(max_concurrency)`.
  - Retry 429/5xx/timeouts up to `retries` times with sleep `backoff_base_s * 2**attempt`; then `RequestFailed`. Other 4xx → `RequestFailed` immediately. 403 on CLOB host → `ClobForbidden` immediately.
  - Responses decoded as UTF-8 (`json.loads(resp.content.decode("utf-8"))`).

- [ ] **Step 1: Write the failing tests** (all `@pytest.mark.anyio`, `cfg_http` with `retries=3`, `backoff_base_s=0`, high rps caps):
  - `test_sends_user_agent`: MockTransport records request; assert `request.headers["user-agent"] == cfg["user_agent"]`.
  - `test_retries_429_then_succeeds`: responses 429, 429, 200 `{"ok": true}` → returns `{"ok": True}`, 3 calls.
  - `test_5xx_exhausts_retries`: always 503 → `RequestFailed`, calls == `retries + 1`.
  - `test_clob_403_fails_fast`: 403 on `CLOB + "/books"` → `ClobForbidden`, exactly 1 call, message contains "User-Agent".
  - `test_other_4xx_no_retry`: 400 → `RequestFailed` with `.status == 400`, 1 call.
  - `test_decodes_utf8`: body `'{"t": "46-47°F"}'.encode("utf-8")` → `"46-47°F"`.
- [ ] **Step 2:** `uv run pytest tests/test_http.py -v` → FAIL.
- [ ] **Step 3:** Implement `Http` per the interface. Token bucket: track `next_allowed` time per host, `await asyncio.sleep` until it, advance by `1/rps`.
- [ ] **Step 4:** Tests PASS.
- [ ] **Step 5:** Commit `"http client with UA, rate limit and retries"`, push.

---

### Task 3: Raw IO + Gamma listing + series

**Files:**
- Create: `src/pmscan/rawio.py`, `src/pmscan/gamma.py`, `tests/test_gamma.py`

**Interfaces:**
- Consumes: `Http`, `GAMMA`.
- Produces:
  - `rawio.append_jsonl(path: Path, obj) -> None`, `rawio.read_jsonl(path: Path) -> list`, `rawio.write_json(path, obj)`, `rawio.read_json(path)` — UTF-8, `ensure_ascii=False`, create parent dirs.
  - `async gamma.list_markets(http: Http, raw_path: Path, limit_pages: int | None = None) -> list[dict]` — `GET /markets/keyset?limit=100&closed=false[&after_cursor=]`, appends each full page response as one JSONL line, stops when `next_cursor` absent/empty or `limit_pages` reached, returns markets deduped by `id` (first occurrence wins).
  - `gamma.markets_from_raw(pages: list[dict]) -> list[dict]` — same dedupe, used by `build`.
  - `async gamma.fetch_series(http: Http, slugs: set[str], raw_path: Path) -> dict[str, dict]` — concurrent `GET /series?slug=<s>` (response may be a list → take `[0]`; empty → skip). Saves trimmed `{"slug", "title", "recurrence"}` per line (full series carry huge `events[]`). Failed slug → logged, skipped.

- [ ] **Step 1: Write the failing tests** (MockTransport serving canned pages):
  - `test_follows_cursor_until_absent`: page1 has `next_cursor:"c2"`, page2 has none → 2 requests, second has `after_cursor=c2`, returns all markets.
  - `test_limit_pages`: 3 available pages, `limit_pages=2` → 2 requests.
  - `test_dedupes_market_ids_across_pages`: id `"7"` on both pages → returned once. **(Review Focus 4)**
  - `test_raw_jsonl_utf8`: market with `groupItemTitle "46-47°F"` → raw file read back via `read_jsonl` contains `"46-47°F"`; one line per page.
  - `test_fetch_series_trims_and_saves`: `/series?slug=chicago-daily-weather` returns `[{"slug":..., "recurrence":"daily", "events":[...]}]` → result `{"chicago-daily-weather": {"slug":..., "title":..., "recurrence":"daily"}}`, saved line has no `events` key.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Tests PASS.
- [ ] **Step 5:** Commit `"gamma keyset listing + series fetch, raw saved as jsonl"`, push.

---

### Task 4: CLOB books

**Files:**
- Create: `src/pmscan/clob.py`, `tests/test_clob.py`

**Interfaces:**
- Consumes: `Http`, `CLOB`, `RequestFailed`, `rawio.append_jsonl`.
- Produces: `async clob.fetch_books(http: Http, token_ids: list[str], batch_size: int, raw_path: Path) -> tuple[dict[str, dict], int]` → `(books_by_asset_id, n_skipped_tokens)`. Sequential batches of `POST /books` with body `[{"token_id": t}, ...]`. Each successful batch response appended as one JSONL line. On `RequestFailed` for a batch: halve the batch size, retry that batch's tokens in halves once; if the halves succeed, keep the halved size for the rest of the run; if they fail, count those tokens as skipped and continue. `ClobForbidden` propagates.
- `clob.books_from_raw(lines: list[list[dict]]) -> dict[str, dict]` keyed by `asset_id` (used by `build`).

- [ ] **Step 1: Write the failing tests:**
  - `test_keyed_by_asset_id_even_if_reordered_or_missing`: request `["a","b","c"]`, transport returns books for `c, a` only → keys `{"a","c"}`, skipped `0` (a missing book isn't a failed request). **(Review Focus 3)**
  - `test_halves_batch_on_error_and_keeps_size`: `batch_size=4`, 8 tokens, transport returns 400 when `len(body) > 2` → all 8 books returned; every successful request after the first failure has `len(body) <= 2`.
  - `test_skips_batch_when_halves_fail` (`backoff_base_s=0`, since 500 retries before halving): `batch_size=4`, tokens `[a, b, bad, c]`, any request containing `bad` → 500 → halves `[a, b]` OK, `[bad, c]` skipped → `n_skipped == 2`, books for `a, b` returned.
  - `test_forbidden_propagates`: 403 → `ClobForbidden`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Tests PASS.
- [ ] **Step 5:** Commit `"batched /books fetch, halves batch size on errors"`, push.

---

### Task 5: Record fixtures + parse

**Files:**
- Create: `src/pmscan/record_fixtures.py`, `tests/fixtures/*.json`, `src/pmscan/parse.py`, `tests/test_parse.py`

**Interfaces:**
- `uv run python -m pmscan.record_fixtures` (manual, network) writes:
  - `markets_page.json` — one `/markets/keyset?limit=100&closed=false` response.
  - `series_chicago.json` — `/series?slug=chicago-daily-weather` (trim `events` to 3).
  - `weather_event.json` — `/events?slug=<first open event in that series>` (event shape; nested markets may lack `events[]`).
  - `weather_markets.json` — that event's bucket markets in **listing shape** (`/markets?slug=<bucket slug>` per bucket, or `/markets/keyset` filtered), so each carries `events[0].seriesSlug/tags`. Parse, classify and pipeline tests use this file, not the nested event markets.
  - `books_weather.json` — `POST /books` for both tokens of 3 buckets of that event (6 books).
  - Derived, each with top-level `"_derived": "<how>"`: `book_empty_bids.json` (a real book with `bids: []`), `book_thin.json` (a real book with asks truncated to its best level only, so $100 can't fill).
- Produces `parse.MarketRow` (dataclass) with fields:
  `market_id, condition_id, slug, question, group_item_title, event_id, event_slug, event_title, series_slug, neg_risk, tags: list[str], start_date, end_date, created_at` (datetimes tz-aware UTC or None), `volume_24h, volume_1wk, volume_total, liquidity, gamma_best_bid, gamma_best_ask, gamma_spread, last_trade_price` (float|None), `outcomes: list[str], primary_outcome: str|None, outcome_prices: list[float], token_ids: list[str], tick_size, min_order_size, fees_enabled, fee_rate, fee_exponent, rewards_min_size, rewards_max_spread, enable_order_book, accepting_orders, resolution_source, description, notes: list[str]`.
- `parse.parse_market(raw: dict) -> MarketRow` — never raises on a single bad market; bad/missing field → None + note.
  - Event fields from `raw["events"][0]` (`id, slug, title, seriesSlug, tags[].slug` lowercased); no events → None + note.
  - `fee_rate`: `feeSchedule.rate` if present; else `0.0` if `feesEnabled is False`; else None + note `"fee rate unknown"`. `fee_exponent`: `feeSchedule.exponent` else 1.
- `parse.orderbook_ok(row) -> bool` = `enable_order_book and accepting_orders`.

- [ ] **Step 1:** Write `record_fixtures.py` using `Http`; run it once; inspect files. Confirm (a) markets in `markets_page.json` and `weather_markets.json` carry `events[0].tags` and `events[0].seriesSlug` — **if they don't, stop**: classification depends on them, re-plan the event lookup before continuing; (b) the weather description names the METAR station (e.g. KORD). Commit fixtures with the script.
- [ ] **Step 2: Write the failing tests:**
  - `test_weather_bucket`: parse a market from `weather_markets.json` → `outcomes == ["Yes","No"]`, `len(token_ids) == 2`, `"°F" in group_item_title`, `fee_rate == 0.01`, `series_slug.endswith("-daily-weather")`, `end_date.tzinfo is not None`.
  - `test_keyset_page_parses_all`: every market in `markets_page.json` parses without raising.
  - `test_non_yes_no_outcomes`: synthetic raw `outcomes='["Lakers","Celtics"]'`, two token ids → `primary_outcome == "Lakers"`, `token_ids[0]` is the Lakers token. **(Review Focus 1)**
  - `test_null_best_bid_stays_none`: `bestBid: None` → `gamma_best_bid is None`.
  - `test_malformed_token_ids`: `clobTokenIds="not json"` → `token_ids == []`, a note mentions `clobTokenIds`.
  - `test_fees_disabled_means_zero`: no `feeSchedule`, `feesEnabled False` → `fee_rate == 0.0`.
- [ ] **Step 3:** Run → FAIL. **Step 4:** Implement. **Step 5:** PASS.
- [ ] **Step 6:** Commit `"fixture recorder + parse raw markets into rows"`, push.

---

### Task 6: Metrics (most important module)

**Files:**
- Create: `src/pmscan/metrics.py`, `tests/test_metrics.py`

**Interfaces:**
- `Level = tuple[Decimal, Decimal]` (price, shares)
- `levels(raw: list[dict]) -> list[Level]` — from `{"price": str, "size": str}`, sorted best-first is the caller's job.
- `best_bid(bids: list[Level]) -> Decimal | None`, `best_ask(asks: list[Level]) -> Decimal | None`
- `depth_within(levels: list[Level], ref: Decimal, cents: Decimal, side: str) -> tuple[Decimal, Decimal]` → (shares, usd); `side="ask"` includes `price <= ref + cents/100`, `"bid"` includes `price >= ref - cents/100`.
- `fill_cost(asks: list[Level], usd: Decimal) -> tuple[Decimal, Decimal] | None` → (avg_price, slippage_cents); None if book runs out.
- `fillable_usd(asks: list[Level], max_slippage_cents: Decimal) -> Decimal`
- `taker_fee_per_share(rate: Decimal, exponent: Decimal | int, p: Decimal) -> Decimal` = `rate * (p*(1-p))**exponent`
- `book_metrics(yes_book: dict | None, no_book: dict | None, fee_rate: float | None, fee_exponent: float | None, bet_sizes: list[int], max_slippage_cents: float) -> dict` → keys (floats/None): `book_ts, best_bid, best_ask, mid, spread_cents, bid_depth_shares_2c, ask_depth_shares_2c, ask_depth_usd_2c, fill_cost_<N>_avg_price, fill_cost_<N>_slippage_cents, fillable_usd_at_max_slippage, taker_fee_at_mid_per_share, round_trip_cost_cents, entry_cost_cents, no_best_ask, no_fillable_usd_at_max_slippage, book_empty_side: bool, fee_exponent_unexpected: bool, notes: list[str]`. `yes_book is None` → all numeric fields None, note `"no book"`. Fee fields None if `fee_rate` None or mid None.

`fillable_usd` algorithm (the one body worth pinning):

```python
T = best_ask + max_slippage_cents / 100
cost = shares = Decimal(0)
for p, s in sorted(asks):                       # ascending price
    if (cost + p * s) / (shares + s) <= T:
        cost += p * s; shares += s              # whole level keeps avg within T
    else:
        x = (T * shares - cost) / (p - T)       # partial shares so avg == T exactly
        return cost + p * x
return cost                                      # whole book within T
```

**Test book ("Chicago+")**, in real API order (bids ascending, asks descending):
`bids = [{"price":"0.50","size":"146"},{"price":"0.51","size":"6"}]`, `asks = [{"price":"0.60","size":"100"},{"price":"0.57","size":"32"},{"price":"0.55","size":"142"}]`

- [ ] **Step 1: Write the failing tests** (compare Decimals exactly unless noted; floats with `pytest.approx(rel=1e-6)`):
  - `test_best_prices_ignore_list_order`: best_bid `0.51`, best_ask `0.55`.
  - `test_spread_mid`: `book_metrics` → `spread_cents == 4.0`, `mid == 0.53`.
  - `test_depth_2c`: ask shares `174`, ask usd `96.34`; bid shares `152`.
  - `test_depth_boundary_included` (parametrize best_ask over `"0.551","0.333","0.07","0.01"`, tick 0.001 and 0.01): a level at exactly `best_ask + 0.02` is included.
  - `test_fill_20_and_50_at_best`: avg `0.55`, slippage `0`.
  - `test_fill_100_walks_book`: avg ≈ `0.5552470850` (100/180.1), slippage ≈ `0.5247085` cents.
  - `test_fill_insufficient_depth`: same book without the 0.60 level → `fill_cost(asks, 100) is None`; `book_metrics` notes contain `"insufficient depth for $100"`.
  - `test_fillable_2c`: `153.14`. `test_fillable_1c`: `112.84`. `test_fillable_whole_book`: max_slippage 10c → `156.34`.
  - `test_fee_values`: rate 0.01 at p=0.5 → `0.0025`; at p=0.05 → `0.000475`; rate 0.05 at 0.5 → `0.0125`.
  - `test_round_trip_and_entry` (fee 0.01): `round_trip_cost_cents ≈ 4.4982`, `entry_cost_cents ≈ 2.2491`.
  - `test_empty_bid_side`: bids `[]` → `best_bid None`, `mid None`, `spread_cents None`, `book_empty_side True`, fill_cost fields still computed from asks.
  - `test_no_side`: no_book asks `[{"price":"0.50","size":"100"},{"price":"0.49","size":"146"}]` → `no_best_ask 0.49`, `no_fillable_usd_at_max_slippage 121.54` (2c).
  - `test_missing_book`: `yes_book=None` → `best_ask None`, notes contain `"no book"`. **(Review Focus 3)**
  - `test_fee_exponent_flag`: exponent 2 → `fee_exponent_unexpected True`.
  - `test_fixture_books`: `book_empty_bids.json` → empty side flagged; `book_thin.json` → `fill_cost_100_avg_price is None`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** PASS.
- [ ] **Step 5:** Commit `"book metrics: spread, depth, fill cost, fees"`, push.

---

### Task 7: Classification

**Files:**
- Create: `src/pmscan/classify.py`, `tests/test_classify.py`

**Interfaces:**
- `categorize(row: MarketRow) -> str` — ordered rules table `RULES: list[tuple[str, Callable[[MarketRow], bool]]]`, first match wins, exactly spec §10 order and keyword lists, case-insensitive on tag slugs and `event_title`/`question`. Fallback `"other"`.
- `reference_source(category: str) -> str` — spec §10 mapping; unmatched → `"none"`.
- `kalshi_hint(category: str) -> bool` — True for `economics`, `weather-*`, `politics*`. (Stored as its own column instead of overwriting `reference_source`, so the score's `!= "none"` check stays clean.)
- `station(row: MarketRow) -> str | None` — ICAO code: `ids=([A-Z]{4})` in `resolution_source`, else a 4-letter uppercase code within ~80 chars of "METAR" in `description`. Verify against the recorded weather fixture.
- `top_tags(rows: Iterable[MarketRow], n: int = 50) -> list[tuple[str, int]]`.

- [ ] **Step 1: Write the failing tests:**
  - `test_weather_fixture`: weather fixture row → `"weather-daily-temp"`, `reference_source` contains `"METAR"`, `station(row) == "KORD"` (or whatever the fixture's station is — assert the value seen in Task 5 Step 1).
  - `test_soccer_before_sports`: tags `["sports","epl"]` → `"sports-soccer"`; `["nba"]` → `"sports-other"`.
  - `test_crypto_shortterm`: title `"Bitcoin Up or Down - 5 min"`, tags `["crypto"]` → `"crypto-shortterm"`; tags `["bitcoin"]` title `"BTC above 100k?"` → `"crypto"`.
  - `test_economics`: tags `["fed"]` → `"economics"`, `kalshi_hint True`.
  - `test_fallback`: no tags, plain title → `"other"`, `reference_source == "none"`.
  - `test_top_tags_counts`.
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** PASS.
- [ ] **Step 5:** Commit `"category + reference source rules"`, push.

---

### Task 8: Filters

**Files:**
- Create: `src/pmscan/filters.py`, `tests/test_filters.py`

**Interfaces:**
- `hours_to_end(end_date: datetime | None, scan_time: datetime) -> float | None`
- `passes_prefilter(row: MarketRow, scan_time: datetime, cfg: dict) -> bool` — `orderbook_ok(row)` AND (`volume_24h >= min_volume_24h` OR `liquidity >= min_liquidity`, None counts as 0) AND `end_date > scan_time`.
- `fits_bankroll(m: dict, cfg: dict) -> bool` — `m` holds `passed_prefilter, book_empty_side, spread_cents, fillable_usd_at_max_slippage, hours_to_end`; spec §9 definition with inclusive bounds. Any None → False.

- [ ] **Step 1: Write the failing tests** (scan_time fixed `2026-12-08T14:30Z`):
  - `test_prefilter_thresholds`: vol 49.99 & liq 199.99 → False; vol 50 → True; liq 200 → True.
  - `test_prefilter_past_or_missing_end`: end = scan_time → False; end None → False.
  - `test_prefilter_requires_orderbook`: `accepting_orders False` → False.
  - `test_fits_boundaries`: spread 5.0 True / 5.01 False; fillable 50 True / 49.99 False; hours 1 True / 0.99 False; hours 720 True / 720.01 False; `book_empty_side True` → False; `spread_cents None` → False.
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** PASS.
- [ ] **Step 5:** Commit `"prefilter + fits-bankroll filters"`, push.

---

### Task 9: Report tables + score

**Files:**
- Create: `src/pmscan/report.py`, `tests/test_report.py`

**Interfaces:**
- Consumes: the markets DataFrame (one row per market; columns = spec §8 plus `primary_outcome`, `kalshi_hint`, `station`, `orderbook_ok`).
- Produces:
  - `EVENTS_PER_WEEK = {"hourly": 168, "daily": 7, "weekly": 1, "monthly": 0.25}`
  - `series_score(n_fits: int, n_open_events: int, recurrence: str | None, ref_source: str, median_fillable: float | None, median_spread: float | None) -> float` — spec §11 formula exactly; None medians → 0.
  - `category_table(df) -> pd.DataFrame` — spec §11 `categories.csv` columns, sorted by `n_fits_bankroll` desc.
  - `series_table(df) -> pd.DataFrame` — spec §11 `series.csv` columns plus `n_open_events`, `score`; only series with ≥1 prefiltered market; `series_slug` None excluded.
  - `write_report(run_dir: Path, df: pd.DataFrame, meta: dict, books: dict[str, dict]) -> Path` — writes `categories.csv`, `series.csv`, `summary.md` (UTF-8); returns summary path. Summary sections exactly spec §11 items 1–5 (the run header also shows `n_skipped_book_tokens` and `n_failed_series` from meta, per spec §13), including the printed score formula, top-3 book levels per side (best-first) for one example market per shortlisted series, first 300 chars of its description, and the Caveats footer.

- [ ] **Step 1: Write the failing tests:**
  - `test_score_daily`: `series_score(22, 2, "daily", "nws...", 85, 2.9) ≈ 22.5690` (77 × 0.85 / 2.9).
  - `test_score_no_reference_is_zero`: ref `"none"` → `0`.
  - `test_score_spread_floor`: spread 0.5 → divides by 1.
  - `test_score_unknown_recurrence`: recurrence None, n_fits 3 → per_week 3.
  - `test_series_table_excludes_unprefiltered_and_none_slug` on a 6-row hand-built df.
  - `test_category_table_columns_and_sort`.
  - `test_write_report_utf8`: df row with `group_item_title "46-47°F"` → `summary.md` read with `encoding="utf-8"` contains `"°F"`, `"Shortlist"`, `"Caveats"`, the stage-count line `"listed"`. **(Review Focus 5)**
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** PASS.
- [ ] **Step 5:** Commit `"category/series rollups, score and summary.md"`, push.

---

### Task 10: Pipeline (scan + build)

**Files:**
- Create: `src/pmscan/pipeline.py`, `tests/test_pipeline.py`

**Interfaces:**
- `async scan(cfg: dict, out_dir: Path, limit_pages: int | None = None, transport: httpx.AsyncBaseTransport | None = None) -> Path` — creates `out_dir/<run_id>/`, writes `raw/meta.json` `{run_id, scan_time}` first, then: `list_markets` → parse → collect series slugs → `fetch_series` → prefilter → `fetch_books` for all token_ids of prefiltered rows → updates meta with `finished_at`, `duration_s`, `n_skipped_book_tokens`, `n_failed_series` → `build(run_dir, cfg)` → `write_report`. Returns run dir. Prints stage counts and `top_tags(rows, 50)`.
- `build(run_dir: Path, cfg: dict) -> tuple[pd.DataFrame, dict, dict]` → `(df, meta, books)`. Reads only `raw/markets.jsonl`, `raw/series.jsonl`, `raw/books.jsonl`, `raw/meta.json`. For every parsed market: `orderbook_ok`, `passed_prefilter` (using `meta["scan_time"]`), category, reference_source, kalshi_hint, station, `series_recurrence`, `hours_to_end`, and — for prefiltered rows — `book_metrics(books.get(token_ids[0]), books.get(token_ids[1]), ...)`, then `fits_bankroll`. `notes` joined with `"; "`. Writes `markets.parquet` and `markets.csv`. Adds stage counts to meta (`n_listed, n_orderbook, n_prefiltered, n_books, n_fits`).

- [ ] **Step 1: Write the failing tests:**
  - `test_scan_end_to_end_offline`: MockTransport routes `/markets/keyset` → fixture `markets_page.json` patched to include the markets from `weather_markets.json` and no `next_cursor`; `/series` → `series_chicago.json`; `/books` → books from `books_weather.json` filtered to requested ids. Assert run dir has `raw/{markets,series,books}.jsonl`, `meta.json`, `markets.parquet`, `markets.csv`, `summary.md`, `categories.csv`, `series.csv`; at least one weather row has non-null `best_ask`.
  - `test_build_uses_meta_scan_time`: after the scan above, set `meta.json` `scan_time` to a fixed value, call `build` twice with `datetime.now` irrelevant (no sleep needed — just assert) → `hours_to_end` for one row equals `(end_date - meta scan_time)` in hours exactly, and both builds give identical `hours_to_end` and `fits_bankroll` columns. **(Review Focus 2)**
  - `test_build_missing_book_doesnt_crash`: drop one prefiltered token from `books.jsonl` → that row has `best_ask` NaN/None and notes contain `"no book"`. **(Review Focus 3)**
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** PASS (`uv run pytest -v`, whole suite).
- [ ] **Step 5:** Commit `"wire scan and build, report rebuilds offline from raw"`, push.

---

### Task 11: CLI

**Files:**
- Create: `src/pmscan/cli.py`, `tests/test_cli.py`

**Interfaces:**
- `main(argv: list[str] | None = None) -> int`. First line: `sys.stdout.reconfigure(encoding="utf-8")`.
  - `scan [--config config.toml] [--out data] [--limit-pages N]` → `asyncio.run(pipeline.scan(...))`, prints the summary path. `ClobForbidden` → print its message, return 2.
  - `report RUN_DIR [--config config.toml]` → `build` + `write_report`, prints the summary path, no network.

- [ ] **Step 1: Write the failing test** `test_report_command_offline`: copy the run dir produced the same way as Task 10's end-to-end test into `tmp_path`, delete `summary.md`, run `main(["report", str(run_dir)])` → returns 0 and `summary.md` exists again.
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** PASS; also `uv run pmscan --help` exits 0.
- [ ] **Step 5:** Commit `"cli: scan and report commands"`, push.

---

### Task 12: Live smoke run + first full run + tuning

No new modules. Each fix found here gets its own commit.

- [ ] **Step 1:** `uv run pmscan scan --limit-pages 2`. Expected: finishes in under a minute and writes `summary.md`. Open one weather bucket's row in `markets.csv` and compare best bid/ask/spread with the Polymarket website by eye. If they disagree, stop and debug (spec: a wrong spread is worse than none).
- [ ] **Step 2:** Full run `uv run pmscan scan` (~6–10 min). Record in a short note: prefiltered count (if >20k, raise thresholds), any `ClobForbidden`/skipped batches, the working `/books` batch size, and wall time.
- [ ] **Step 3:** Read the printed top-50 tags. Adjust `RULES` keyword lists in `classify.py` so big tags aren't falling into `"other"`. Add a test for each new rule. Re-run `uv run pmscan report data/<run_id>` (no rescan needed). Commit `"tune category rules after first real run"`.
- [ ] **Step 4:** Fee exponent check: pick one market with `fee_exponent != 1` if any were flagged, else one fee-enabled market. Compare `taker_fee_at_mid_per_share` against the fee Polymarket's UI shows. Write the result into spec §17. Commit.
- [ ] **Step 5:** Tune `config.toml` thresholds if the fit counts are degenerate (all or nothing). Commit `"tune thresholds after first full scan"`.
- [ ] **Step 6:** Fix whatever broke (expect at least one bug). Each fix: failing test first, then the fix, then commit.

---

### Task 13: README

**Files:**
- Modify: `README.md`

- [ ] **Step 1:** Cover: what it is (one paragraph, "tradeability, not edge"), install (`uv sync`), run (`scan`, `--limit-pages`, `report`), output files, how to read `summary.md` (stage counts, fits, score formula, caveats), and where the roadmap lives (spec §18).
- [ ] **Step 2:** Commit `"readme: how to run it and read the summary"`, push.

---

## Not planned (spec §15 step 15, optional)

`--history` and `pmscan compare` are left out. Add them only after the first real shortlist exists and a second snapshot is actually needed. The `/events/keyset` vs `/markets/keyset` benchmark is also skipped unless listing time turns out to matter.

# Weather Edge Test Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Backtest one frozen rule (ECMWF forecast vs Polymarket daily-high-temperature mids) on Apr–Dec 2026, write a verdict to `data/backtest/summary.md`, and add `check`/`score` commands for live paper picks.

**Architecture:** New subpackage `pmscan.weather`. Every download is cached as one file per request under `data/cache/` (atomic write, so an interrupted run resumes). An offline assembly step turns cached events + forecasts + prices into hindsight-safe `Day` records; the rule runs on those. Rule constants live in code (`weather/rule.py`), not `config.toml`, so they can't be tuned casually.

**Tech Stack:** Python 3.12, httpx (existing `pmscan.http.Http`), scipy (MLE fit, normal CDF), zoneinfo + tzdata, pandas (CSV out), pytest.

**Spec:** `docs/superpowers/specs/2026-12-07-weather-edge-test-design.md`

## Global Constraints

- Read-only. No orders, wallet, API keys.
- Frozen rule: entry 18:00 city-local on target−1; latest `ecmwf_ifs025` run started ≥ 8 h before entry; normal(forecast high + bias, sigma), bias/sigma by MLE on which bucket won, only days resolved before entry, ≥ 30 past days; price = last hourly point ≤ entry; skip city-day if mids sum outside 0.90–1.10; never filter on volume; cost = mid + 2c + taker fee at rate 0.01; pick max (prob − cost) Yes bucket if ≥ 3c and price 5–95c; stake $2.
- Verdict table copied exactly from the spec (Task 9).
- Do not use Open-Meteo historical-forecast, past-ensemble, or `previous_day1` data.
- Outcomes come from closed markets' `outcomePrices` only. No weather observations.
- Read and write all files as UTF-8 (CSV with BOM, like the scanner).
- Tests use recorded fixtures, no network.

## Decisions fixed before any results (Left to the builder)

- **Fit unit:** per (series, station). Denver/Paris/Taipei changed station; the station is in the event text, so known at entry.
- **Smoothing:** expanding window of all past resolved days for that series+station, interval-censored normal MLE (L-BFGS-B, bias ∈ [−10, 10] °C, sigma ∈ [0.5, 10] °C, start 0 / 1.5). Work in °C; °F edges converted.
- **Bucket edges:** whole-degree labels widened by 0.5 (`38-39°F` → [37.5, 39.5) °F; `13°C` → [12.5, 13.5); `X or below` → (−∞, X+0.5); `X or higher` → [X−0.5, ∞)). Accept `-`, `–`, `−`. Bucket set must be contiguous and cover (−∞, ∞), else skip.
- **Run fallback:** if the chosen run is unavailable, try the run 6 h and 12 h earlier (never later).
- **Price window:** fetch `[entry − 12 h, entry]`; use last point with `t ≤ entry`. Any bucket with no point → skip city-day.
- **Fee:** taker fee at p = mid + added cost (the approximate buy price), via `metrics.taker_fee_per_share`.
- **Shares:** stake / cost per share. Profit = shares × won − stake.
- **4c variant:** rerun the whole rule with 4c added cost (picks can change).
- **Market Brier:** mids normalised to sum 1 per city-day.
- **Bootstrap:** 10,000 resamples of whole target dates, seed 0, percentile 95% interval of (total profit / bets).
- **Resolved-at:** latest of the event's and its markets' `closedTime`.
- **Event cleaning:** drop `arch-` twins when a non-`arch-` event exists for the same series+date (still ambiguous → skip); drop events whose resolved-at is before the end of the target local day; need exactly one `["1","0"]` winner (via `outcomes` index of "Yes").
- **Live check horizon:** events whose target date is tomorrow in the city's local time. Comparable = within 60 min of 18:00 local.

**Amendment 2026-12 (before any results were read).** The event-cleaning filter "drop events whose resolved-at is before the end of the target local day" used hindsight. Polymarket settles every bucket once the high passes the top bucket's edge, so whole events close early mostly on days the top bucket won, and the filter dropped those days from both the test and every later fit. It is replaced by "skip city-days whose market had closed at or before entry" (a trader at 18:00 couldn't bet those). `resolved_at` stays the time a day becomes usable for fits. The rule itself (entry, run, model, cost, pick) is unchanged. See `docs/handoff/01-review-findings.md` F2.

## Review Focus

1. Open-Meteo daily quota (10k/day, 5k/h) runs out mid-download → stop cleanly, keep everything cached, rerun resumes. Test: 429 "Daily" stops without losing files.
2. A run less than 24 h old reported "not available" → not cached as unavailable (it may just be unpublished). Test in Task 4.
3. DST days (23/25 local hours) → daily high uses exactly the hours of that local date. Test in Task 4.
4. Unknown bucket label / non-contiguous bucket set → skip with reason, no crash. Test in Task 2.
5. `check` run twice → no duplicate pick for the same event and comparability; `score` never changes logged pick columns. Tests in Tasks 11–12.

---

### Task 1: Config, dependencies, HTTP hosts

**Files:**
- Modify: `pyproject.toml` (add `scipy>=1.13`, `tzdata>=2024.1`), `config.toml`, `src/pmscan/http.py`
- Test: `tests/test_http.py`

**Interfaces:**
- Produces: `RequestFailed.body: str | None` (first 300 chars of the error body); `Http` gets rate buckets for `single-runs-api.open-meteo.com` and `api.open-meteo.com` (shared, `[http].openmeteo_rps_cap`) and `aviationweather.gov` (`[http].aviationweather_rps_cap`).
- `config.toml` `[weather]`: `series` (the 49 `*-daily-weather` slugs incl. hong-kong), `start_date = "2026-04-03"`, `cache_dir = "data/cache"`, `backtest_dir = "data/backtest"`, `paper_csv = "data/paper.csv"`. `[http]`: `openmeteo_rps_cap = 1.3` (≈4,700/h, under 5,000/h), `aviationweather_rps_cap = 2`.

- [ ] Test `test_error_body_kept`: handler returns 400 `{"reason":"The requested model run is not available"}` → `RequestFailed.body` contains "not available".
- [ ] Test `test_openmeteo_host_is_rate_limited`: Http built with config containing `openmeteo_rps_cap` has a bucket for `single-runs-api.open-meteo.com`.
- [ ] Run → FAIL. Implement. Run full suite → PASS. `uv sync`. Commit.

### Task 2: Events — download, cache, parse

**Files:**
- Create: `src/pmscan/weather/__init__.py`, `src/pmscan/weather/events.py`
- Test: `tests/weather/test_events.py`, fixtures `tests/fixtures/weather/closed_event.json`, `open_event.json`

**Interfaces:**
- `Bucket(label: str, lo: float, hi: float, unit: Literal["F","C"], yes_token: str, won: bool | None)` frozen dataclass; lo/hi already widened.
- `CityDay(series: str, slug: str, target: date, station: str | None, buckets: tuple[Bucket, ...], resolved_at: datetime | None, fee_rate: float)`.
- `class Skip(Exception)` — `.args[0]` is the reason.
- `parse_label(label: str) -> tuple[float, float, str]` (raises `Skip("bad label")`).
- `station_from_text(text: str) -> str | None` using `(?:ids=|site=|wunderground\.com/history/daily/\S*?/)([A-Za-z]{4})\b`, upper-cased.
- `parse_event(raw: dict, closed: bool) -> CityDay` (raises `Skip` with reasons: `"bad label"`, `"buckets not contiguous"`, `"no single winner"`, `"no target date"`).
- `clean(raws: list[dict], start: date, closed: bool) -> tuple[list[CityDay], Counter]` — start filter, arch-twin rule, parse skips counted.
- `async download_events(http, series: list[str], cache_dir: Path, closed: bool, refresh: bool) -> list[dict]` — pages `GET /events?series_slug=&closed=&limit=100&offset=`; closed events cached as `cache_dir/events/closed/<series>.json` (one file per series, atomic); open events never cached.

- [ ] Tests: `parse_label` for `"38-39°F"`→(37.5, 39.5, "F"), `"25–26°F"`, `"13°C"`→(12.5, 13.5, "C"), `"-2°C or below"`→(−inf, −1.5, "C"), `"−1°C"`, `"56°F or higher"`→(55.5, inf, "F"), `"foo"`→Skip.
- [ ] Tests on the real closed fixture: station `KORD`, target from `eventDate`, 11 buckets, exactly one `won`, yes token taken by `outcomes.index("Yes")`, resolved_at = max closedTime. Open fixture parses with `won=None`.
- [ ] Tests: `clean` drops `arch-` twin, keeps lone `arch-`; gap in buckets → `"buckets not contiguous"`; two winners → `"no single winner"`; date before start filtered.
- [ ] Test `download_events` with MockTransport: 2 pages (100 + 3), second call reads cache (zero requests).
- [ ] Implement, PASS, commit.

### Task 3: Stations — coordinates and time zone

**Files:** Create `src/pmscan/weather/stations.py`; Test `tests/weather/test_stations.py`

**Interfaces:**
- `Station(code: str, lat: float, lon: float, tz: str)`.
- `async load_stations(http, codes: set[str], cache_path: Path) -> dict[str, Station]` — coords from `aviationweather.gov/api/data/stationinfo?ids=A,B&format=json`, tz from `api.open-meteo.com/v1/forecast?latitude=..&longitude=..&timezone=auto&forecast_days=1` (multi-location list). Cache `cache_dir/stations.json`; only missing codes are fetched. Codes the station API doesn't know are absent from the result.

- [ ] Test: MockTransport serving recorded stationinfo + timezone fixtures → `Station("KORD", 41.96017, -87.93161, "America/Chicago")`; second call makes no requests; unknown code absent.
- [ ] Implement, PASS, commit.

### Task 4: Forecasts — run choice, daily high, cached download; start the download

**Files:** Create `src/pmscan/weather/forecasts.py`; Modify `src/pmscan/cli.py`; Test `tests/weather/test_forecasts.py`

**Interfaces:**
- `entry_time(target: date, tz: str) -> datetime` (UTC) = 18:00 local on target − 1.
- `candidate_runs(entry: datetime) -> list[datetime]` = [latest 00/06/12/18Z run ≤ entry − 8 h, −6 h, −12 h].
- `daily_high(fc: dict, target: date, tz: str) -> float | None` — fc = `{"time": [...GMT iso...], "temperature_2m": [...]}`; max over hours whose local date == target; None if any of them is missing/null.
- Cache file `cache_dir/forecasts/<station>/<YYYY-MM-DDTHH>.json`: `{"time", "temperature_2m"}` or `{"unavailable": reason}`.
- `load_forecast(cache_dir, station: str, entry: datetime) -> tuple[datetime, dict] | None` — offline, walks `candidate_runs`; returns first cached data; unavailable → next; not cached → None.
- `async ensure_forecast(http, cache_dir, st: Station, entry: datetime, now: datetime) -> tuple[datetime, dict] | None` — same walk, fetching missing runs from `single-runs-api.open-meteo.com/v1/forecast` (`hourly=temperature_2m, models=ecmwf_ifs025, run=, timezone=GMT, forecast_days=4`). 400 whose body contains "not available" → unavailable (cached only if run < now − 24 h). Other errors propagate.
- `class QuotaExhausted(Exception)`.
- `async download_forecasts(http, cache_dir, jobs: list[tuple[Station, datetime]], now, max_calls: int | None) -> dict` (counts) — jobs sorted oldest entry first; on 429 with "daily" in body → raise `QuotaExhausted`; "hourly" → sleep 600 s and retry; other 429 → sleep 65 s and retry.
- CLI: `pmscan backtest --download-only [--max-forecast-calls N] [--refresh-events]`.

- [ ] Tests: `entry_time(date(2026,7,1),"America/Chicago")` = 2026-06-30 23:00Z; Tokyo → 2026-06-30 09:00Z; `candidate_runs(23:00Z)` → [12Z, 06Z, 00Z]; `candidate_runs(09:00Z)` → [00Z, prev 18Z, prev 12Z].
- [ ] **Leak test** `test_later_run_never_used`: cache holds the candidate run and a later run (≥ entry − 8 h) with very different temps → `load_forecast` returns the earlier run.
- [ ] Tests: unavailable primary falls back to −6 h; fresh (< 24 h) unavailable not written to cache; old one is.
- [ ] Test DST: target 2026-03-08 America/Chicago has 23 local hours; 2026-11-01 has 25; `daily_high` uses exactly those; one null → None.
- [ ] Test 429 "Daily API request limit exceeded" → `QuotaExhausted`, already-written files stay.
- [ ] Implement, PASS, commit, push. **Start the real download in the background** (`--max-forecast-calls 9800` to keep quota for `check`).

### Task 5: Prices — batch history at entry

**Files:** Create `src/pmscan/weather/prices.py`; Modify `cli.py` (download-only also fetches prices); Test `tests/weather/test_prices.py`

**Interfaces:**
- `price_at(points: list[dict], entry_ts: int) -> float | None` — last `p` with `t ≤ entry_ts`.
- `async download_prices(http, cache_dir, jobs: list[tuple[CityDay, datetime]]) -> dict` — `POST /batch-prices-history {"markets": yes_tokens, "start_ts": entry−12h, "end_ts": entry, "fidelity": 60}`; cache `cache_dir/prices/<series>/<target>.json` = `{"entry_ts", "history": {token: points}}`.
- `load_prices(cache_dir, cd: CityDay, entry: datetime) -> list[float | None] | None` — one mid per bucket, None if not cached.

- [ ] **Leak test** `test_later_price_ignored`: points at entry−1h (0.30) and entry+1h (0.90) → 0.30.
- [ ] Test download with MockTransport, then cached (no requests).
- [ ] Implement, PASS, commit, push. Run the price download.

### Task 6: Model — bucket probabilities and MLE fit

**Files:** Create `src/pmscan/weather/model.py`; Test `tests/weather/test_model.py`

**Interfaces:**
- `to_c(x: float, unit: str) -> float` (inf-safe).
- `bucket_probs(mu_c: float, sigma_c: float, buckets: Sequence[Bucket]) -> list[float]` (sums to 1 for a full partition).
- `fit(past: list[tuple[float, float, float]]) -> tuple[float, float]` — each tuple = (forecast high °C, winner lo °C, winner hi °C); returns (bias, sigma).

- [ ] Tests: probs sum to 1; mu centred in a 2°F bucket gets the largest prob; °F edges converted. Fit on 400 synthetic days (true bias +1.0, sigma 1.2, 1 °C buckets, seed 0) recovers bias within 0.2, sigma within 0.2. Sigma never below 0.5.
- [ ] Implement, PASS, commit.

### Task 7: Rule — cost, pick, settle

**Files:** Create `src/pmscan/weather/rule.py`; Test `tests/weather/test_rule.py`

**Interfaces:** constants `ADDED_COST = 0.02`, `ADDED_COST_ALT = 0.04`, `FEE_RATE = 0.01`, `MIN_EDGE = 0.03`, `MIN_PRICE = 0.05`, `MAX_PRICE = 0.95`, `STAKE = 2.0`, `SUM_MIN = 0.90`, `SUM_MAX = 1.10`, `MIN_PAST_DAYS = 30`, `ENTRY_HOUR = 18`, `RUN_LEAD_HOURS = 8`.
- `cost_per_share(price: float, added: float, fee_rate: float = FEE_RATE) -> float` = p + fee(p), p = price + added.
- `sum_ok(mids: Sequence[float]) -> bool`.
- `choose(probs, prices, added) -> int | None` — max edge; None unless edge ≥ 0.03 and 0.05 ≤ price ≤ 0.95.
- `settle(cost: float, won: bool, stake: float = STAKE) -> float`.

- [ ] Tests: `cost_per_share(0.50, 0.02)` = 0.52 + 0.01·0.52·0.48 = 0.524992; edge 0.029 → None; edge 0.03 at price 0.04 → None; picks the larger edge; `settle(0.5, True)` = 2.0, `settle(0.5, False)` = −2.0; `sum_ok([0.5,0.39])` False, `[0.5,0.6]` True.
- [ ] Implement, PASS, commit.

### Task 8: Backtest assembly and rule run (hindsight-safe)

**Files:** Create `src/pmscan/weather/backtest.py`; Test `tests/weather/test_backtest.py`

**Interfaces:**
- `Day(cd: CityDay, station: Station, entry: datetime, run: datetime, high_c: float, mids: list[float] | None)`.
- `assemble(city_days, stations, cache_dir) -> tuple[list[Day], Counter]` — skips counted: `no station`, `no coordinates`, `closed before day ended`, `no forecast`, `forecast incomplete`.
- `run_rule(days: list[Day], added: float) -> tuple[list[dict], list[dict], Counter]` → (bets, bucket rows, skips). For each day sorted by entry: past = same (series, station) days with `resolved_at < entry` (and a winner); `< 30` → `warm-up`; no/partial prices → `no price`; `not sum_ok` → `price sum off`; else probs, Brier rows (our prob, market prob = mid/sum, outcome), and pick.
- bet dict keys: `series, station, target, entry, run, bucket, prob, mid, cost, edge, won, profit, bias, sigma, n_past`.

- [ ] **End-to-end leak test** `test_future_mutation_changes_nothing` on synthetic caches in `tmp_path` (2 cities × 45 days): record bets for day X; then mutate later runs' temps, price points after X's entry, and outcomes of days resolved at/after X's entry; rerun → X's bet identical.
- [ ] **Positive control** `test_past_mutation_changes_result`: mutate the chosen run's temps for X (or a pre-entry outcome) → X's probs differ.
- [ ] Tests: warm-up counted for first 30 days; station change restarts warm-up.
- [ ] Implement, PASS, commit.

### Task 9: Stats, verdict, summary.md

**Files:** Create `src/pmscan/weather/summary.py`; Test `tests/weather/test_summary.py`

**Interfaces:**
- `stats(bets: list[dict]) -> dict` (bets, wins, win_rate, profit, profit_per_bet).
- `bootstrap_range(bets, draws=10_000, seed=0) -> tuple[float, float]` — resample target dates.
- `brier(rows) -> tuple[float, float]` (ours, market).
- `verdict(profit: float, lo: float, profit_4c: float) -> str`:
  - `profit <= 0` → `"Dead"` (includes zero bets)
  - `lo > 0 and profit_4c > 0` → `"Promising"`
  - otherwise → `"Unclear"`
- `write_summary(out_dir, bets, bets_4c, rows, funnel: Counter, meta: dict) -> Path` — writes `summary.md` (plain-language verdict first, then funnel, headline table, 4c line, Brier, by-month, by-city, decisions list, limits), `bets.csv`, `bets_4c.csv`, `buckets.csv` (UTF-8 BOM).

- [ ] Tests: verdict cases (−1→Dead; 0 bets→Dead; lo 0.01 & 4c +→Promising; lo 0.01 & 4c −→Unclear; lo −0.1 & profit + → Unclear); bootstrap deterministic with seed and dates as clusters; summary contains "Verdict", funnel counts, by-month rows.
- [ ] Implement, PASS, commit.

### Task 10: `pmscan backtest` end-to-end

**Files:** Modify `src/pmscan/cli.py`; Test `tests/weather/test_cli_weather.py`

- [ ] Test: CLI `backtest` with a MockTransport-backed Http (fixtures) and tmp cache writes `summary.md`.
- [ ] Wire: download events → stations → forecasts → prices (all cached) → assemble → run_rule(0.02), run_rule(0.04) → write_summary. `QuotaExhausted` → print progress + "rerun later, it resumes", exit 3.
- [ ] PASS, commit, push. When the download is complete, run `uv run pmscan backtest` on full data.

### Task 11: `pmscan check`

**Files:** Create `src/pmscan/weather/live.py`; Modify `cli.py`; Test `tests/weather/test_live.py`

**Interfaces:**
- `async check(http, cfg, now: datetime) -> list[dict]` — open events (target = tomorrow local), forecast via `ensure_forecast(entry=now)`, fit on cached closed history resolved before now, `POST /books` for Yes tokens; mids from books for `sum_ok`; cost = best ask + fee at ask (market `feeSchedule.rate`); same `choose` (added = 0 since ask is real); fillable via `metrics.fillable_usd(asks, 2)`.
- `append_picks(path: Path, picks: list[dict]) -> int` — append-only; skips a pick whose (slug, comparable) is already logged.
- Columns: `logged_at, slug, series, station, target, run, high_c, bias, sigma, n_past, bucket, prob, ask, fee, cost, edge, fillable_usd, stake, comparable, minutes_from_entry, result, profit, scored_at`.

- [ ] Tests: offline check over fixture open event + books + forecast → one pick row with comparable flag right; second append of same pick adds nothing; logged rows unchanged byte-for-byte.
- [ ] Implement, PASS, commit, push. Run `uv run pmscan check` live.

### Task 12: `pmscan score`

**Files:** Modify `live.py`, `cli.py`; Test `tests/weather/test_live.py`

**Interfaces:** `async score(http, path: Path, now) -> int` — for rows with empty `result`, `GET /events?slug=`; if closed with one winner, fill `result` (won/lost), `profit`, `scored_at`; all other columns unchanged.

- [ ] Test: resolved fixture → result filled, pick columns identical; open event → untouched.
- [ ] Implement, PASS, commit, push. Run `uv run pmscan score` live.

### Task 13: README

- [ ] Add a "Weather edge test" section: what it is, the three commands, download quota note (two days, resumes), what summary.md means, the verdict table, limits. Commit, push.

# Plan 02: harness fixes for the weather backtest

Goes with `docs/handoff/01-review-findings.md` (F1-F18 below refer to it). Harness fixes only: nothing here changes `rule.py` constants, the probability math, or which bucket the rule picks on a given city-day. The one exception is F2: it changes which city-days are in the sample, because the current filter uses hindsight.

## Ground rules for every step

- Read `AGENTS.md` first. Use `uv run ...` for everything. If imports fail on macOS, run `chflags nohidden .venv/lib/python*/site-packages/*.pth` (step A0 makes pytest immune to this).
- **Blind.** Don't run `pmscan backtest` (with or without data), `scan` or `check` for real. Don't open `data/backtest/*` or `data/paper.csv`. The only data command allowed is the offline `pmscan datacheck` from step A8, and only if `data/cache/` exists on the machine. It must never print profit, win rate, Brier, log score or a verdict.
- **No downloads**, no new Open-Meteo or Polymarket calls outside tests (tests use `httpx.MockTransport`).
- **Frozen.** Don't change:
  - the constants in `rule.py`, or `cost_per_share`, `choose`, `settle`, `sum_ok`
  - `model.fit` or `model.bucket_probs` results (wrappers that return the same numbers are fine)
  - the forecast cache layout `data/cache/forecasts/<station>/<run>.json`
  - the price cache layout
  - `live.COLUMNS` or anything that rewrites `paper.csv`
- **The golden test from A1 must stay green** through every later step. If a step has to change it, stop and explain why in the commit message and the final summary. Only A3 might, and only if its fixture has early closes.
- One step = one or two commits, short human messages, push after each. Run the full suite before each commit.
- Diagnostics go **below** the verdict in `summary.md` under a heading like "Diagnostics (not part of the verdict)". The verdict line and its inputs stay exactly as the spec defines them.

---

## Tier A: before anyone reads a verdict

### A0. pytest finds `src` on its own (F13)
- `pyproject.toml`: add `pythonpath = ["src"]` under `[tool.pytest.ini_options]`.
- `AGENTS.md` macOS note: say that pytest failed too (before this fix), and that the hidden flag can come back after `uv sync`.
- Test: hide the `.pth` (`chflags hidden ...`), run `uv run pytest -q`, expect green, then unhide it.
- Commit: `pytest: add src to pythonpath`

### A1. Golden snapshot of today's picks
- New `tests/weather/test_golden.py`:
  - build two deterministic synthetic worlds (reuse `build` from `test_backtest.py`, or copy it)
  - run `assemble` → `score_days` → `place_bets(…, 0.02)` and `place_bets(…, 0.04)`
  - compare against `tests/fixtures/weather/golden_bets.json`
- Store, and compare:
  - the set of scored slugs, with per-day `probs`, `bias`, `sigma` and `n_past`
  - the set of bet slugs at 2c and at 4c
  - for each bet, **only the fields that exist today** (save that key list in the JSON)
- Later steps add columns (A6 `price_age_min`, B3 `fit_ok`, C1 `engine`). Extra keys must not fail the test; changed values or a changed set of slugs must.
- Compare floats with `pytest.approx(rel=1e-9)`.
- Generate the JSON **from the current code before any other change**. Commit the generator as a function in the test file, guarded behind an env var (`PMSCAN_REGEN_GOLDEN=1`).
- Commit: `golden test for current picks`

### A2. Leak tests that don't trust the code under test (F8)
New `tests/weather/test_leaks.py`, alongside the existing tests (keep those):
- **Independent clock.** The test computes entry times itself: `datetime.combine(target - 1 day, time(18), ZoneInfo(tz)).astimezone(UTC)`. It computes the allowed run as that minus 8h, floored to 00/06/12/18Z. It never calls `entry_time` or `candidate_runs`. Add literal spot checks:
  - Chicago target 2026-07-15 → entry 2026-07-14 23:00Z, run 12Z
  - Chicago target 2026-11-20 → entry 2026-11-20 00:00Z, run 2026-11-19 12Z
  - Tokyo → entry 09:00Z, run 00Z
  - Kolkata → entry 12:30Z, run 00Z
  - London (BST) → entry 17:00Z, run 06Z
- **Realistic world.**
  - Cities in America/Chicago (summer and November dates), Europe/London, Asia/Tokyo and Asia/Kolkata, 45+ days each.
  - Hourly forecasts with a daily cycle peaking at 15:00 local. **Plus**, in each day's run file, a +15 °C spike in one hour that is inside the target's UTC day but outside its local day. A smooth cycle alone won't catch a wrong day window (M11), because the UTC day still contains 15:00 local. Examples of where the spike goes:
    - Chicago: 23:00 local on D−1, which is 04:00Z or 05:00Z on D.
    - Tokyo: 01:00 local on D+1, which is 16:00Z on D.
    - Kolkata: 00:30 local on D+1, which is 19:00Z on D.
    - London in BST: 00:00 local on D+1, which is 23:00Z on D.

    Each day reads only its own run file, so spikes don't leak into neighbouring days.
  - Markets resolve 5-90 minutes after local midnight, seeded random. Keep the November Chicago dates: there, the previous day resolves on the same UTC date as entry, which is the only setup that catches M7d.
  - Keep Chicago and London in the world. M2 (5h lead) picks a forbidden run there but not in Tokyo.
- **Forbidden inputs**, each mutated to wild values, must leave day X's probabilities and bet unchanged:
  - runs at allowed + 6h and allowed + 12h
  - price points at entry + 1s, + 30 min and + 59 min
  - outcomes of every day resolved after X's entry
- **Boundary days:**
  - Day Y resolves at X.entry − 1 min: flipping Y's winner **must** change X's probabilities.
  - Day Z resolves at X.entry + 1 min: flipping Z's winner must **not** change them.
- **Fallback.** The allowed run is cached as unavailable, the −6h run has data, and a newer forbidden run also has data. Expect the −6h run to be used.
- **Acceptance.** Run the mutation check below. Every mutation must make **`test_leaks.py`** fail; failing only the literal unit tests elsewhere doesn't count.
- Commit: `leak tests with an independent clock and realistic resolution times`

**Mutation check (run at the end of A2 and again at the very end).** Save as a script in your scratchpad, not the repo:

```bash
#!/bin/bash
# Usage: mut.sh  (from anywhere). Applies one mutation at a time to a copy of src/ and runs tests/weather/test_leaks.py.
REPO=/path/to/polymarket-scanner; WORK=$(mktemp -d)
run() {
  rm -rf $WORK/src && cp -R $REPO/src $WORK/src
  python3 - "$WORK/src/pmscan/weather/$2" "$3" "$4" <<'PY'
import sys
p, old, new = sys.argv[1:]
s = open(p).read(); assert s.count(old) == 1, "pattern not found once"; open(p, "w").write(s.replace(old, new))
PY
  (cd $REPO && PYTHONPATH=$WORK/src uv run pytest -q -p no:cacheprovider tests/weather/test_leaks.py 2>&1 | tail -1 | sed "s/^/[$1] /")
}
run M1  rule.py      "RUN_LEAD_HOURS = 8" "RUN_LEAD_HOURS = 2"
run M2  rule.py      "RUN_LEAD_HOURS = 8" "RUN_LEAD_HOURS = 5"
run M3  prices.py    'before = [pt for pt in points if pt["t"] <= entry_ts]' 'before = list(points)'
run M4  prices.py    'before = [pt for pt in points if pt["t"] <= entry_ts]' 'before = [pt for pt in points if pt["t"] <= entry_ts + 3599]'
run M5  backtest.py  'p.cd.resolved_at is not None and p.cd.resolved_at < d.entry' 'p.cd.resolved_at is not None'
run M6  backtest.py  'if p.cd.resolved_at is not None and p.cd.resolved_at < d.entry' 'if p.cd.target < d.cd.target'
run M7a backtest.py  'p.cd.resolved_at < d.entry' 'p.cd.resolved_at < d.entry + timedelta(hours=1)'
run M7b backtest.py  'p.cd.resolved_at < d.entry' 'p.cd.resolved_at < d.entry + timedelta(hours=6)'
run M7c backtest.py  'p.cd.resolved_at < d.entry' 'p.cd.resolved_at < d.entry + timedelta(hours=12)'
run M7d backtest.py  'p.cd.resolved_at < d.entry' 'p.cd.resolved_at.date() <= d.entry.date()'
run M8  backtest.py  'p.cd.resolved_at is not None and p.cd.resolved_at < d.entry' 'p.cd.resolved_at is not None and (p.cd.resolved_at < d.entry or p is d)'
run M9  forecasts.py 'datetime.combine(target - timedelta(days=1), time(ENTRY_HOUR)' 'datetime.combine(target, time(ENTRY_HOUR)'
run M10 forecasts.py '    for run in candidate_runs(entry):
        path = run_path(cache_dir, station, run)
        if not path.exists():' '    for run in [candidate_runs(entry)[0] + timedelta(hours=6), *candidate_runs(entry)]:
        path = run_path(cache_dir, station, run)
        if not path.exists():'
run M11 forecasts.py '    zone = ZoneInfo(tz)
    start' '    zone = UTC
    start'
run M12 rule.py      "ENTRY_HOUR = 18" "ENTRY_HOUR = 20"
```

The patterns match the code as of commit `8df0195`. If a later step moves code (C1 moves forecast loading behind the engine seam), update the patterns to hit the same logic. Every line must report at least one failure or error (a fixture error counts as caught). Baseline, checked against `tests/weather/test_backtest.py` before A2: M1, M2, M7a, M7b, M7c, M7d, M11 and M12 all pass it (not caught), and M7a-c pass the whole suite.

### A3. Remove the outcome-dependent early-close filter (F2)
- **If `data/cache/` is on this machine:** implement A8's early-close count first, or run it as a throwaway script in your scratchpad, and note the winner-position counts in your final summary. Either way, the fix stands, because the filter is hindsight.
- In `backtest.assemble`, replace "closed before day ended" (`backtest.py:56-58`) with "closed at or before entry": `resolved_at is not None and resolved_at <= entry` → skip. Update `commands.ASSEMBLE_STEPS`.
- Leave `resolved_at` untouched as the fit-availability time.
- Tests:
  - An event that resolved at 15:00 local on its target day, top bucket won, is **kept** as a test day, and it is used in the fit of the day after (its `resolved_at` is before that day's entry).
  - An event closed before its own entry is skipped with the new reason.
  - Update `test_assemble_skip_reasons`.
- Add a short "Amendment 2026-12" note to `docs/superpowers/plans/2026-12-07-weather-edge-test.md` under "Decisions fixed before any results": the early-close filter used hindsight; it's replaced by "closed at or before entry"; the rule itself is unchanged.
- Commit: `drop the early-close filter, it selected on the outcome`

### A4. No verdict from an incomplete sample (F5)
- `forecasts.py`: add `forecast_status(cache_dir, station, entry) -> "ok" | "not downloaded" | "unavailable at source"`. It must agree with `load_forecast`. Test both on the same caches.
- `assemble`: split "no forecast" into "forecast not downloaded" and "no run at source".
- `score_days`: split "no price" into "prices not downloaded" (no file) and "no price at entry" (file but a bucket has no point).
- `commands.backtest`: pass download failure counts and these skips to `write_summary`.
- `summary.py`:
  - Add a coverage-by-month table (city-days, forecast ok, prices ok).
  - If any job is "not downloaded" or any download failed, the verdict section says **"Incomplete data, no verdict"** with the counts.
  - A new `--allow-incomplete` flag on `pmscan backtest` prints the verdict anyway, under a warning line.
- Tests:
  - A synthetic world with one forecast file deleted gives "Incomplete data" and no verdict word.
  - With `allow_incomplete=True`, the warning and the verdict both appear.
  - A complete world is unchanged (golden test still green).
- Commit: `no verdict when the cache is incomplete`

### A5. Event hygiene (F12)
- `download_events`: tag each raw event with the series slug that was requested (`"_series_requested": slug`). This also works for cached files, since they're named by slug. `parse_event` uses it when present and falls back to `seriesSlug`.
- `clean`: dedupe raws by `id` (keep the first) before grouping, and count "duplicate id".
- Station check, used by A8: for each series, list the stations with first date, last date and count. Flag a code that doesn't appear in that event's description or resolution source.
- Tests:
  - Two identical raws give one city-day, not two "duplicate city-day" skips.
  - A missing `seriesSlug` still gets the right series.
  - The station table flags `/daily/pe/lima/SPJC` parsed as `LIMA`.
- Commit: `events: requested series name, dedupe by id, station table`

### A6. Price age (F3)
- `prices.load_prices`: keep its return value. Add `load_price_times(...)` returning each bucket's point timestamp, or `None`.
- `Day` gets `price_ts: tuple[int | None, ...] | None = None`, filled in `assemble`.
- `bets.csv` gets `price_age_min` (the picked bucket) and `max_price_age_min` (all buckets). `buckets.csv` gets `price_age_min`.
- Tests:
  - Ages are computed from `entry_ts - t`.
  - A point exactly at entry has age 0.
  - The golden test is unchanged.
- Commit: `record how old each entry price was`

### A7. Cost diagnostics (F1)
In `summary.py` or a new `weather/diagnostics.py`:
- `profit_curve(scored, [0, .01, .02, .03, .04, .06, .08, .10])`: bets and profit per bet at each added cost (picks redone via `place_bets`), plus the break-even added cost by linear interpolation.
- By mid band (5-10c, 10-20c, 20-50c, 50-95c): bets and profit per bet.
- A bound line: for bets with mid < 0.10, profit if the cost were `cost_per_share(2 * mid, 0.0)`. Same picks.
- `spread_by_band(paths)`: reads saved books (`data/cache/checks/*/books.jsonl`, format from `clob.fetch_books`) and optionally scanner `markets.parquet` weather rows. Returns, per mid band, the median and 90th percentile of `ask - mid` and the share of no-bid books.
- `summary.md` shows all of the above under Diagnostics, with the empirical spread table beside the curve, or "no saved books found".
- Tests:
  - Curve monotone on a synthetic world.
  - Break-even found where profit crosses 0.
  - `spread_by_band` on `tests/fixtures/books_weather.json` and `book_empty_bids.json`.
  - The verdict inputs are unchanged.
- Commit: `break-even cost curve and spread by price band`

### A8. `pmscan datacheck`: a blind data-quality report
- New subcommand. Offline only: it reads `data/cache/`. If there's no cache, it says so and exits 0.
- Writes `data/datacheck.md` (not inside `data/backtest/`, which stays unopened) and prints it. Contents:
  - coverage by month (A4)
  - full skip funnel
  - **early-close days (old filter) by winning bucket position: lowest / middle / top** (F2)
  - price-age distribution for buckets with mid ≥ 5c: share over 1h, 3h, 6h (F3)
  - resolution source by series × month (metar / wunderground / nws-cli / other, from `resolutionSource` and the description) (F7)
  - station table (A5)
  - forecast run used: primary / −6h / −12h counts (F4)
  - price files with missing token histories (F5)
- Must not compute or print profit, win rate, Brier, log score, bets or a verdict.
- Tests:
  - On a synthetic cache, the report contains the sections.
  - Its text contains none of `profit`, `Brier`, `Verdict`, `win rate`, `log score` (case-insensitive).
- Commit: `datacheck: data quality report with no results in it`

---

## Tier B: diagnostics (below the verdict, never feed it)

### B1. Bootstrap (F6, F14)
- `bootstrap_range`: sort the date keys before resampling. The output may shift slightly; update the existing tests' expectations only if they hard-code values (they don't today).
- Add `block_bootstrap_range(bets, block="week")`, which resamples ISO weeks. Show it on the line after the spec's range: "95% range resampling whole weeks (more conservative, not used for the verdict)".
- Add `paired_score_range(rows)`: a week-block bootstrap of (ours − market) for Brier and log score.
- Tests:
  - Order invariance: shuffle the bets and get the same range.
  - Weekly blocks give a range at least as wide as dates on a world with a positively autocorrelated profit series (seeded).
- Commit: `bootstrap: sort dates, add week blocks and paired score ranges`

### B2. Calibration and log score (F9)
- Calibration table with bins 0-5, 5-10, 10-20, …, 90-100%: count, mean predicted and observed rate, for ours and for the market.
- Log score is the mean −ln(p of the winning bucket), with p clipped at 1e-6, for ours and the market's.
- Tests: hand-checked small rows.
- Commit: `calibration table and log score`

### B3. Fit health (F10)
- `model.fit_info(past) -> (bias, sigma, converged, at_bound)`. `fit` becomes a wrapper returning the same two numbers; assert equality in a test.
- `Scored` gets the flags. `bets.csv` gets `fit_ok`.
- Diagnostics:
  - counts of non-converged and at-bound fits
  - a list of days with |z| > 4, using the winning bucket's finite edge for open-ended buckets
  - results by `n_past` band (30-60, 60-120, 120+)
- Tests: degenerate past data hits a bound and is flagged; the golden test is unchanged.
- Commit: `flag fits that hit bounds or didn't converge`

### B4. Placebo (F9)
- `placebo_days(days, seed=0)`: permute `high_c` across dates within each (series, station), and keep everything else. Run `score_days` and `place_bets`.
- Report bets, profit per bet, Brier and log score under "Placebo (forecasts shuffled; should lose about the cost)".
- Test: on a synthetic world with fair mids, the placebo's profit per bet is below 0, and its Brier is worse than the real model's.
- Commit: `placebo run with shuffled forecasts`

### B5. Breakdowns (F4, F7, F16)
- Profit per bet and Brier by:
  - forecast run used (primary / −6h / −12h)
  - unit (°F / °C)
  - resolution source
  - before and after 2026-05-12 (the IFS cycle change)
- Tests: grouping keys correct on synthetic bets.
- Commit: `breakdowns by run, unit, source and model cycle`

### B6. Log run availability during `check` (F4)
- At the start of `live.check`, make one GET to `https://api.open-meteo.com/data/ecmwf_ifs025/static/meta.json`. Append `{"checked_at", "last_run_initialisation_time", "last_run_availability_time"}` to `data/cache/checks/run_availability.jsonl`.
- Any error, of any exception type → one warning line, and check carries on.
- Watch out: the existing `test_live.py` handler sends every `api.open-meteo.com` request to `tz_reply`, which reads `latitude` and will raise. Route the handler by path (`/data/ecmwf_ifs025/static/meta.json`) in the tests.
- Don't touch `paper.csv` or `COLUMNS`. Run-used vs first-candidate can be derived later from the existing `run` and `logged_at` columns.
- Tests:
  - MockTransport serving a meta.json gives a line appended.
  - A 500 still produces picks.
  - The `COLUMNS` list is unchanged (assert against a literal copy).
- Commit: `check: log when the newest ecmwf run became available`

---

## Tier C: engine seam and provenance (F17)

### C1. Engine interface
- New `src/pmscan/weather/engines.py`:

```python
@dataclass(frozen=True)
class EngineForecast:
    run: datetime            # initialisation time, UTC
    available_at: datetime   # when a trader could have had it, UTC
    hourly: dict             # {"time": [UTC ISO strings], "temperature_2m": [°C]}

class Engine(Protocol):
    name: str
    def forecast(self, station: Station, entry: datetime) -> EngineForecast | None: ...  # cache only

class EcmwfOpenMeteo:  # name = "ecmwf_ifs025"; wraps load_forecast; available_at = run + RUN_LEAD_HOURS
```

- The harness function `engine_high(engine, st, target, entry)` raises `LookaheadError` if `available_at > entry`. It computes the high with the shared `daily_high`.
- `assemble(..., engine=None)` defaults to `EcmwfOpenMeteo(cache_dir)`. `Day` gets `engine: str = "ecmwf_ifs025"`.
- The cache layout for the default engine is unchanged. New engines must use `data/cache/engines/<name>/…`.
- Tests:
  - The golden test is unchanged.
  - A fake engine with `available_at = entry + 1 min` raises.
  - A fake engine's hourly data goes through the same `daily_high` (DST case).
- Commit: `engine seam for forecast sources`

### C2. Same sample for every engine
- `common_days(by_engine: dict[str, list[Day]]) -> dict[str, list[Day]]` keeps only slugs present for every engine. Call it **before** `score_days`, so warm-up, fit history and test days match.
- Tests:
  - Engine B is missing 3 days, so both engines end up with identical slugs, `n_past` and warm-up skips.
  - Two engines with identical forecasts give identical bets.
  - Prices and costs don't depend on the engine (the function signatures take no engine).
- Commit: `compare engines on the same city-days only`

### C3. Lag-24 engine (free lead-time sensitivity, F4/F9)
- `EcmwfLag24(cache_dir)`: for target D it uses the run chosen for target D−1, from `load_forecast(cache, code, entry_time(D - 1, tz))`. `available_at = run + 8h`. `daily_high` already returns `None` if the 96h run doesn't cover D's local day.
- Summary diagnostic: "Same rule with a run ~24h older". Run through `common_days` with the default engine.
- Tests:
  - It never uses a run newer than D−1's allowed run.
  - `available_at <= entry`.
  - Days are skipped when the run doesn't cover the day.
- Commit: `diagnostic: same rule with a day-older run`

### C4. Provenance stamp
- `summary.md` header lines:
  - git commit and whether the tree is dirty (`git rev-parse`, or "unknown")
  - engine name
  - rule constants as a one-line dict
  - cache fingerprint: sha256 over sorted `slug|run|price entry_ts` of the scored days
- Tests:
  - The fingerprint is stable across runs and changes when one price file changes.
  - A missing `git` gives "unknown".
- Commit: `stamp summary with commit, engine and sample fingerprint`

### C5. Fetch guards (F15)
- `_fetch` raises `RequestFailed`-like `ValueError` if `utc_offset_seconds != 0`, or if `hourly_units.temperature_2m` isn't `°C`. This only affects new downloads.
- Test: the fixture with the offset changed raises, and nothing is cached.
- Commit: `forecasts: refuse replies that aren't GMT and °C`

### C6. Docs
- README: under the weather section, list the diagnostics and `datacheck`, and say the verdict is unchanged.
- `AGENTS.md` "Current status": the harness review is done, and what's left (the user decisions below).
- Rerun the mutation check and paste its output into the final summary.
- Commit: `docs: harness diagnostics and datacheck`

---

## Data checks for the machine that has `data/cache/` (no results shown)

Run only `uv run pmscan datacheck`, and only after A8 exists. Copy these numbers into the final summary:

1. Early-close days by winning bucket position (F2).
2. Price age shares over 1h, 3h and 6h (F3).
3. Coverage by month, and anything "not downloaded" (F5).
4. Resolution sources by series × month: any `nws-cli`? Any series that switched source? (F7)
5. Forecast run used: primary / −6h / −12h (F4).

## Needs a user decision (don't implement)

- **U1. Price realism in the rule (F1, F3).** A spread that depends on the mid band instead of a flat 2c, a higher minimum mid, or a cap on price age. Any of these is a new rule version (v2), fixed before it sees results, and judged on dates after it's written.
- **U2. Verdict statistics (F6).** Should the verdict use the week-block range instead of single dates, and should there be a minimum number of dates or bets? This changes the verdict table, so decide before the first run.
- **U3. Holdout (F9).** Reserve dates for later engine and v2 comparisons (for example, every target date from 2026-10-15 on, or every fourth week) before the first engine comparison. v1's verdict stays on all test days, as the spec says.
- **U4. Downloads for sensitivity (F4).** A "one run older" sensitivity needs about 12,000 more Open-Meteo calls. Closing-line value needs post-entry prices from a network that reaches Polymarket. Verifying price-history semantics (F3) needs the same network.
- **U5. Model v2 ideas (F10, F16).** Robust likelihood, shrinkage across cities, a rolling or seasonal window, a predictive that includes parameter uncertainty. Each is a separately named v2.
- **U6. NWS CLI days (F7).** If `datacheck` finds CLI-resolved events, switch their daily-high window to local standard time. That's a harness fix, but it changes probabilities, so get an OK.
- **U7. Venue filter.** Write the list of tradeable cities down before reading any per-city numbers.
- **U8. When to unseal.** After tiers A-C land, tag the commit (for example `harness-v1`). The user runs `pmscan backtest` once and reads the verdict.

## Commit order

A0, A1, A2, A3, A4, A5, A6, A7, A8, B1, B2, B3, B4, B5, B6, C1, C2, C3, C4, C5, C6. That's about 21 commits, each pushed. If time runs out, stop at the end of a tier. Tier A on its own already makes the verdict worth reading.

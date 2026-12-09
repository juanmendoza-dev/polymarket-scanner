# Review 01: how far can we trust the weather backtest?

Date: 2026-12-09. Reviewer: Agent 1. Read-only review of `src/pmscan/weather/`, its tests, the weather spec and plan.

## What I did and didn't do

- Read every weather module, every weather test, the spec, the plan, the README and the scanner spec's first-run notes (§17).
- Ran `uv run pytest`: 219 passed. To get there I had to run `chflags nohidden .venv/lib/python*/site-packages/*.pth` (the macOS issue in `AGENTS.md`). Before that, **pytest failed too** (21 collection errors, "No module named pmscan"), not only the `pmscan` command. The hidden flag also came back once during the session. See F13.
- Mutation-tested the leak tests: copied `src/` to a scratch folder, broke one thing at a time and ran `tests/weather` against the broken copy. Results are in F8. The repo was not modified.
- Read Open-Meteo's docs (single runs, ECMWF, historical forecast, previous runs) and fetched one model metadata file (`https://api.open-meteo.com/data/ecmwf_ifs025/static/meta.json`). That is not a forecast call and doesn't count toward the quota.
- Polymarket hosts, including docs.polymarket.com, are unreachable from this network, so the price-history semantics in F3 are **unverified**.
- **Did not look at results.** `data/` on this Mac only holds one scan's `raw/meta.json`. There is no cache, no `data/backtest/` and no `paper.csv`. No downloads were started and no `backtest`/`scan`/`check` was run.

Severity: **critical** means it could flip the verdict's sign or make it unreadable. **Important** means it biases the verdict or hides problems. **Minor** means hygiene. Type: **harness** (fine to fix now), **rule/model** (only as a separately named v2, fixed before it sees results), **user decision**.

## Ranked summary

| # | Severity | Type | Finding |
|---|---|---|---|
| F1 | critical | harness (diagnostics) + user decision | Cost model is a mid + 2c, and the rule's largest-edge pick looks hardest exactly where the mid understates the real ask |
| F2 | critical if confirmed | harness | "Closed before day ended" filter likely drops days by their outcome (top bucket won) |
| F3 | important, unverified | harness (diagnostics) + user decision | Past prices may be stale or not mids; nothing measures how old the price is |
| F4 | important | harness (diagnostics) + user decision | The 8h run lead has under an hour of margin vs observed Open-Meteo availability; the backtest always gets the run, live doesn't |
| F5 | important | harness | A partial cache or failed downloads still produce a verdict; nothing in summary.md says the sample is incomplete |
| F6 | important | harness (report) + user decision | Date-level bootstrap ignores day-to-day correlation, so the 95% range is too narrow |
| F7 | important | harness | Resolution rules changed over time (Wunderground whole °C, METAR tenths, maybe NWS CLI standard-time days); fits pool them silently |
| F8 | important for regressions | harness (tests) | Leak tests pass under some real leak classes; current code is correct |
| F9 | important | harness | Missing diagnostics: placebo, calibration, log score, break-even cost, staleness, lead-time and entry-hour sensitivity |
| F10 | minor (harness) / model part is user decision | harness + rule/model | Fit convergence and bounds unchecked; normal likelihood not robust to outlier days; no shrinkage |
| F11 | context | none | The sample can only detect edges of about 1.5-4c per share, the same size as the cost-model uncertainty |
| F12 | minor | harness | Event hygiene: series name from the payload, no dedupe by id, fragile station regex |
| F13 | minor | harness | pytest has no `pythonpath`, so the suite breaks whenever macOS hides the `.pth` |
| F14 | minor | harness | Bootstrap range depends on the order bets are passed in |
| F15 | minor | harness | Forecast fetch doesn't assert GMT and °C |
| F16 | minor | rule/model (v2 only) | Model non-stationarity: IFS cycle change on 2026-05-12, 3-hourly source data, expanding window |
| F17 | design | harness | Engine-agnostic seam: what's needed so another forecast source gets the identical sample, costs and fitting window |
| F18 | minor | none / document | Small live vs backtest mismatches (price band on ask vs mid, fee rate source) |

---

## F1. The cost model understates the buy price where the rule looks hardest (critical)

**Evidence**
- `rule.py:12` `ADDED_COST = 0.02`, "half the 4c spread seen in the scan". The scan note (`docs/superpowers/specs/2026-12-07-polymarket-scanner-design.md:405`) says the ~4c median spread was for **mid-priced** buckets, in **one snapshot**.
- `rule.py:20-23`: cost = mid + 2c + fee. `rule.py:16`: the mid only has to be at least 5c.
- `live.py:33`: "No bids counts as a bid of 0, like Polymarket's own midpoint and price history (checked 2026-12-08)". So a bucket with no bids and an ask of 12c has a historical mid of 6c. The backtest buys it at about 8.1c; the real price is 12c or more.
- `backtest.py:113-116`: `choose` takes the bucket with the largest probability minus cost. Where the mid sits furthest below the ask (one-sided or wide books, usually cheap buckets), the computed edge is inflated most. So the pick is drawn toward the buckets where the cost error is biggest. That is adverse selection on the cost error, and a fixed 2c (or 4c) add-on doesn't cover it.

**Why it matters.** F11 shows the backtest can only detect edges of roughly 1.5-4c per share. On cheap or one-sided buckets the gap between mid + 2c and the real ask can easily be several cents. This alone could turn "Dead" into "Unclear" or "Promising".

**How to verify (no outcomes needed)**
1. Live books already on disk: every `check` saves the books it read to `data/cache/checks/<time>/books.jsonl` (`live.py:75-77`). Scanner runs save weather rows with best bid and ask in `data/<run>/markets.parquet`. From these, tabulate `ask - mid` and the share of no-bid buckets by mid band (5-10c, 10-20c, 20-50c, 50-95c).
2. In the backtest, count bets whose mid is under 10c. For those, the ask can't be above 2 × mid (ask = 2·mid − bid, and bid ≥ 0).

**Fix (harness, diagnostics only).** The verdict keeps using 2c and 4c as the spec says. Next to it, report:
- a break-even curve: profit per bet and bet count with added cost 0, 1, 2, 3, 4, 6, 8 and 10c (picks redone each time), plus the added cost where profit crosses zero
- results by mid band
- a bound line for picks with mid < 10c: profit if cost = 2 × mid + fee
- the empirical `ask - mid` by mid band from step 1, printed beside the curve, so the reader can see where the real cost sits

**Rule change (user decision, v2 only).** Replace the flat 2c with a spread that depends on the mid band, or raise the minimum mid. Either one would be a new, separately named rule, fixed before it sees results.

## F2. The "closed before day ended" filter probably selects on the outcome (critical if confirmed)

**Evidence**
- `backtest.py:56-58` skips a city-day if `resolved_at` is earlier than local midnight at the end of the target day. `resolved_at` is the latest `closedTime` across the event and its markets (`events.py:113`, `events.py:124`).
- Polymarket closes buckets during the day once they become impossible. In `tests/fixtures/weather/closed_events.json` (London, 2026-04-20, winner 13°C), the 8°C-or-below to 12°C buckets closed at 10:56, 11:10, 11:57, 13:54 and 15:02 UTC **on the target day**.
- When the temperature reaches the open-ended "X or higher" bucket, every bucket's outcome is settled. If Polymarket closes them all at that point, the whole event's `resolved_at` falls inside the target day and this filter drops it. That would happen **only on days when the top bucket won**.
- A trader at 18:00 the day before can't know this, so it is hindsight. Those days also disappear from every later fit (`backtest.py:89-94`), which removes the warmest surprises from bias and sigma. `live.check` inherits the same filter through `assemble` (`live.py:51`).

**How to verify (first data check on the machine with `data/cache/`).** For the city-days this filter skips, count which bucket won: lowest, middle or top. If they are mostly "top", it's confirmed. This prints no profit, Brier score or verdict.

**Fix (harness: it removes hindsight).** Replace it with "closed at or before entry". A trader could see that at 18:00 and couldn't bet. Keep `resolved_at` as the time the outcome becomes usable for fits; it really was known then. Note that the plan's "Decisions fixed before any results" lists this filter ("drop events whose resolved-at is before the end of the target local day"). Removing it changes the sample, so the user should be told. It is still a leak fix, not a rule change.

## F3. Past prices: staleness and meaning are unverified (important)

**Evidence**
- `prices.py:13` fetches `[entry − 12h, entry]`. `prices.py:20-23` takes the last point at or before entry, with no limit on how old it is.
- `tests/fixtures/weather/prices_london.json`: several tokens have only 3 points in the 12h window, with gaps of up to 9 hours. For example, token `1171907735` has points at 05:00, 07:00 and 16:00 UTC, all 0.0005. Since the value repeats, the gaps aren't just "only log when it changes". Timestamps fall a few seconds after the hour (16:00:27), which looks like hourly snapshots. So the `t <= entry` cut probably isn't hiding an intra-hour average, but that is also unverified.
- The spec's "Verified data" section says the **latest** point on a **live** market equals the book mid. That was checked once, on one market. Polymarket shows the last trade price instead of the mid when the spread is wider than 10c (their order book docs; I couldn't load them from this network to confirm the wording). Whether price history follows the same rule is not known. If it does, a wide-spread bucket's history value can be an old trade with a fresh timestamp, and measuring age from `t` won't reveal it.
- The sum check (`rule.py:11`, `rule.py:26-27`) catches missing buckets. It doesn't catch prices that are stale but still add up to about 1.

**Why it matters.** If the price is older than the forecast run, the model "knows" something the price hasn't absorbed. That creates a phantom edge, and the largest-edge pick favours those buckets.

**How to verify**
1. On the PC, with no outcomes needed: the distribution of price age at entry, for all buckets and for the buckets the rule would pick. What share is older than 1h, 3h or 6h?
2. On a network that reaches Polymarket (needs the user): compare saved `check` books (`data/cache/checks/<time>/books.jsonl`) with `prices-history` for the same tokens at the next hourly point, especially buckets with a spread above 10c.

**Fix (harness).** Carry each bucket's price timestamp into `Day`, and write `price_age_min` to `bets.csv` and `buckets.csv`. Report results by age band below the verdict.

**Rule change (user decision, v2 only).** A cap on price age.

## F4. The run may not have been out at entry (important)

**Evidence**
- `rule.py:9` `RUN_LEAD_HOURS = 8`; `forecasts.py:44-47`.
- Open-Meteo metadata, read 2026-12-09 15:30 UTC: the `ecmwf_ifs025` 06Z run (initialised 06:00) became available at 13:12, a **7.2h** lag. That leaves about 48 minutes of margin. This is **one sample**, from a 06Z run. 00Z and 12Z runs have longer horizons and may finish later, and those are the primary run for many cities.
- Open-Meteo's ECMWF page says open data has "an additional delay of 2 hours compared to the real-time IFS dissemination". The single-runs page says global models typically take 4-6 hours.
- The backtest always finds the run, because it was archived later. Live `check` falls back to an older run when the newest isn't out yet (`forecasts.py:118` doesn't cache a "not available" answer for runs under 24h old). So live sometimes uses a run 6h older than the backtest would. This is optimistic. The size is probably small, since a 6h-older run is only slightly worse for a day-ahead high, but nobody has measured it.

**How to verify.** Log `meta.json` once per `check` (one request) to build a distribution of lags by run hour. Count how often `check` used a fallback run.

**Fix.** The logging is harness work. So is the free lead-time sensitivity in F9: the run cached for day D also covers day D+1, so D+1 can be scored with a run about 24h older at no download cost. A proper "one run older" sensitivity needs about 12,000 more Open-Meteo calls, so that is a user decision.

## F5. A partial or failed download still produces a verdict (important)

**Evidence**
- `commands.py:57-59` prints a warning and carries on.
- Failed forecasts (`forecasts.py:170-172`) and failed prices (`prices.py:47-52`) turn into ordinary "no forecast" and "no price" skips.
- `load_forecast` returns `None` both for "not downloaded" and for "all three runs unavailable at the source" (`forecasts.py:72-79`), so the two can't be told apart.
- Forecasts download oldest first (`forecasts.py:156`), so a partial cache silently loses the **latest, most competitive** months.
- `prices.py:53` caches a file even when some tokens came back with no history, and it is never fetched again (`prices.py:44-46`).
- `summary.md` doesn't show download failures or coverage by month.

**Fix (harness).**
- Split "not downloaded" from "unavailable at source".
- Show coverage (forecast and price) by month, and failure counts, in the funnel.
- If any forecast job isn't cached or any download failed, write "Incomplete data, no verdict" in place of the verdict, unless `--allow-incomplete` is passed. In that case, print the verdict with a warning above it.

## F6. The 95% range is too narrow (important)

**Evidence.** `summary.py:38-49` resamples single target dates. Weather regimes last several days, and the fitted bias moves slowly, so errors on neighbouring dates are correlated. Resampling single dates treats them as independent, which makes the range too narrow and "Promising" easier to reach than intended.

**Is the verdict table applied as the spec says?** Yes:
- `summary.py:60-67` gives Dead if profit ≤ 0 (this includes zero bets).
- It gives Promising if the lower bound is above 0 **and** the 4c profit is above 0.
- Everything else is Unclear.
- The spec's table doesn't cover "range above zero but not positive at 4c". The code calls that Unclear, which is the conservative reading and matches the README. Sound.
- One degenerate case: with a single date, the range collapses to a point, so a few winning bets on one date could read "Promising". It's irrelevant at about 200 test dates, but a minimum sample would cost nothing (user decision, since it changes the verdict table).

**Fix (harness, reporting).** Print a 7-day block bootstrap range (resample whole weeks) next to the spec's range, and sort dates before resampling (F14). Using the block range **for the verdict** changes the verdict method, so that is a user decision.

## F7. Resolution rules drifted over the sample (important)

**Evidence**
- The December open event (`tests/fixtures/weather_event.json`) resolves on METAR hourly remarks in tenths of °C. It excludes SPECI, uses a DST-aware local day, rounds half up after converting to °F, and resolves "to the lowest bracket" if no data is published.
- The April London event resolves on Wunderground in whole °C.
- The station regex also accepts `site=...&product=CLI` (`events.py:14`, `test_events.py:46`). NWS CLI climate reports use local **standard** time all year, so during DST their day runs 01:00 to 01:00 daylight time. `daily_high` uses the DST-aware local day (`forecasts.py:56-58`), so for any CLI-resolved event the forecast window is off by one hour during DST.
- Fits pool every rule version within one (series, station) (`backtest.py:84-86`).

**Fix (harness).** Classify the resolution source per event (metar / wunderground / nws-cli / other) and report counts by series and month in the data check (F9, step A8). Flag series whose source changed. If CLI events exist, use the standard-time window for their daily high. That is resolution matching, so it's a harness fix, but it changes probabilities, so tell the user.

## F8. The leak tests pass under some real leak classes (important for regressions; current code is correct)

I broke one thing at a time in a scratch copy and ran `tests/weather` against it:

| Mutation | Caught by |
|---|---|
| M1 `RUN_LEAD_HOURS` 8 → 2 | literal unit tests in `test_forecasts.py` only. **Not** by `test_future_mutation_changes_nothing` |
| M2 `RUN_LEAD_HOURS` 8 → 5 | same as M1 |
| M3 `price_at` ignores entry | `test_prices.py` unit tests; the backtest fixture errors (0 bets) |
| M4 `price_at` allows +59 min | `test_price_at_is_last_point_at_or_before_entry` only |
| M5 fit uses all days in the group | `test_future_mutation_changes_nothing` and the warm-up tests |
| M6 fit uses `target < today` | same as M5 |
| M7 fit uses `resolved_at < entry + 12h` | **nothing** (also +6h and +13h pass; +15h is caught) |
| M8 fit includes the day itself | `test_future_mutation_changes_nothing` |
| M9 entry on the target day, not the day before | literal unit tests only, not the end-to-end leak test |
| M10 newest cached run wins | the end-to-end leak test and others |
| M11 daily high uses the UTC day | DST unit tests only |
| M12 `ENTRY_HOUR` 18 → 20 | literal unit tests only |

Why:
- The synthetic world is built with the code's own `entry_time` and `candidate_runs` (`test_backtest.py:72-79`). If those are wrong, the world is wrong in the same way, so the end-to-end test can't see it. Only literal-value unit tests protect them.
- The synthetic markets resolve 8h after the day ends (`test_backtest.py:76`). Real ones resolve about 1h after: the KORD fixture closed at 07:09Z, which is 01:09 CST, and London at 04:24 BST. So in the tests, the previous day resolves 14h after entry; in reality it's about 7h. Any fit-window leak shorter than 14h is invisible, and a plausible bug (comparing UTC dates, for example) sits inside that gap.

**Fix (harness, tests).**
- Rebuild the world with independently computed literal times.
- Use realistic resolution lags (5-90 minutes after day end).
- Add boundary days that resolve one minute before and one minute after entry.
- Include winter (CST), Asian and half-hour time zones, and a fallback-run day.
- Keep the mutation table above as acceptance checks in the plan.

## F9. Missing diagnostics (important)

None of these feed the verdict. Each answers a question you'd otherwise argue about later.

- **Placebo.** Shuffle forecast highs across dates within each (series, station), seed fixed, and refit and rerun everything. Expected result: profit per bet about minus the cost, and Brier worse than the market's. Anything better means the harness itself is manufacturing profit (F1, F3).
- **Calibration table** for ours and the market's: predicted vs observed win rate by probability bin.
- **Log score** on the winning bucket, ours vs the market's. Also a **paired, date-block bootstrap** of the Brier and log-score differences (right now Brier has no range at all).
- **Break-even added cost and mid-band table** (F1). **Price-age bands** (F3).
- **By forecast run used** (primary vs 6h/12h fallback), **by unit** (°F/°C), **by resolution source** (F7), **by `n_past` band** (30-60, 60-120, 120+), and **before/after 2026-05-12** (F16).
- **Free lead-time sensitivity:**
  - Each cached run has 96 hours, so the run cached for target D also fully covers D+1. Score D+1 with that run, which is about 24h older. No downloads needed.
  - Earlier entry hours are also free for prices (the 12h window is cached). They are only leak-safe when combined with a run old enough for the earlier entry, which the lag-24 run is.
- **Holdout.** Nobody has looked at results yet, so v1's single pre-registered verdict on all test days is legitimate as the spec says. A holdout matters for **later** comparisons (other engines, any v2), because picking the best of several on the same data overfits. Which dates to reserve is a user decision. Reserve them before the first engine comparison.
- **Multiple comparisons.** The by-city table has about 48 rows, so a few cities will look significant by chance. Label it descriptive. The venue filter (which cities you can trade) should be written down before reading it.

## F10. Fit health and robustness (minor harness; model part is a user decision)

**Evidence**
- `model.py:36-37` ignores `res.success`. Nothing flags bias or sigma at their bounds (`model.py:12-13`).
- The normal likelihood isn't robust to outliers. A day that resolved "to the lowest bracket" because no data was published (rules text in `weather_event.json`), or a bad station day, pushes sigma up for every later day of that city, because the window only grows.
- There's no shrinkage. With 30 interval-censored days, bias has a standard error of roughly σ/√30, about 0.25-0.35 °C, and the predictive distribution ignores that uncertainty, so early fits are overconfident. This is measured honestly out of sample, so it's a weakness, not a validity problem.

**Math check.**
- The interval-censored likelihood Φ((hi − f − b)/σ) − Φ((lo − f − b)/σ) is right.
- ±inf edges work through `ndtr`, and °F edges are converted before fitting (`backtest.py:73-75`).
- The half-degree widening matches "rounded to the nearest whole degree, half rounded up".
- Sound.

**Fix (harness).** Record converged / at-bound / `n_past` per scored day, count them in the report, and list days with |z| > 4.

**Model fixes (v2 only, user decision).** Robust likelihood (normal plus a small outlier component), shrinkage across cities, a rolling or seasonal window, a predictive that includes parameter uncertainty.

## F11. Power: what size of edge could this sample even detect? (context)

From the code's own parameters:
- About 11,900 city-days, minus Hong Kong and about 31 warm-up days for each of about 51 city-stations, leaves about 10,000 candidate days and about 217 test dates.
- The bet count isn't known; I assumed 1,500-6,000.
- $2 stake. Per-bet standard deviation is 2·√((1−c)/c), where c is the all-in price: $6 at 10c, $4 at 20c, $2.7 at 35c.
- Lower bound above zero with 80% power.

| price | bets | design effect 1 | design effect 2 |
|---|---|---|---|
| 10c | 3,000 | 15% ROI (1.5c/share) | 22% (2.2c) |
| 20c | 3,000 | 10% (2.0c) | 15% (2.9c) |
| 35c | 3,000 | 7% (2.4c) | 10% (3.4c) |
| 20c | 1,500 | 15% (2.9c) | 20% (4.1c) |

So the smallest detectable edge after costs is about 1.5-4c per share. That's the same size as the cost-model uncertainty in F1 and F3. Read any verdict against the break-even cost curve, not the 2c point alone. "Unclear" is the most likely honest outcome for a small real edge.

## F12. Event hygiene (minor)

- `events.py:119` takes the series name from the payload's `seriesSlug`. If it's ever missing, different cities share the `None` key. They'd be grouped together in `clean` (`events.py:143`) and share a price cache path (`prices.py:27`). Use the slug that was requested instead. It's known in `download_events`, and it's the cache file name.
- `download_events` (`events.py:159-178`) pages by offset with no dedupe. If the list shifts while paging and the same event comes back twice, `clean` drops **both** copies as "duplicate city-day" (`events.py:146-155`). Dedupe by event id first.
- The station is the first regex match (`events.py:107-111`). A Wunderground URL whose city segment has exactly four letters (for example `/daily/pe/lima/SPJC`) would parse as `LIMA`. None of the 49 current slugs look like that, but nothing checks. Add a station table per series (first and last date, count) to the data check, plus a check that the code appears in the description text.

## F13. Test setup (minor)

`pyproject.toml` `[tool.pytest.ini_options]` sets only `testpaths`. With the `.pth` hidden, the whole suite fails to import. The `AGENTS.md` note ("Pytest still passes") is wrong on this machine. Fix: add `pythonpath = ["src"]` and correct the note.

## F14. Bootstrap depends on input order (minor)

`summary.py:42-46` builds `by_date` in the order the bets arrive, and the random indices map onto that order. The same bets in a different order give a slightly different range. Fix: sort the dates. The change is Monte Carlo noise only.

## F15. Forecast fetch guards (minor)

`forecasts.py:98` keeps only times and temperatures. `daily_high` (`forecasts.py:63`) assumes the times are GMT. Nothing asserts `utc_offset_seconds == 0` or that the unit is °C. Fix: assert both in `_fetch` for new downloads. Don't invalidate the existing cache.

## F16. Model non-stationarity (minor; v2 only)

- Open-Meteo's single-runs page: "From May 12, 2026 06 UTC, runs use the updated IFS Cycle 50R1". That is stated for IFS HRES 9 km. The open-data 0.25° product comes from the same operational model, so it probably changed on the same date. Unverified.
- Open-Meteo's metadata for `ecmwf_ifs025` gives a temporal resolution of 10,800 s. The source data is 3-hourly and Open-Meteo interpolates it to hourly, so the daily max can miss the afternoon peak by a city-specific amount. Bias absorbs the average.
- The expanding window mixes all of this.
- Harness part: report before and after 2026-05-12 (F9). Model part: a rolling or seasonal window would be v2.

## F17. Engine-agnostic seam (design, review item 9)

Today the forecast source is wired into `assemble` (`backtest.py:60-68`, `load_forecast` plus `daily_high`). The smallest clean seam:

- **Interface.** An engine returns, from cache only, `(run, available_at, hourly)` for a station and an entry time. `hourly` is `{"time": [UTC ISO], "temperature_2m": [°C]}`. The **harness** computes the daily high with the shared `daily_high`, so every engine uses the same local-day window.
- **The default engine** wraps today's `load_forecast`. It sets `available_at = run + RUN_LEAD_HOURS` and keeps the current cache layout (`data/cache/forecasts/<station>/<run>.json`) **unchanged**, so the PC's two-day download stays valid. New engines get their own folder.
- **Fairness guards:**
  1. The harness, not the engine, checks `available_at <= entry` and raises if it isn't.
  2. The same city-days for every engine: intersect the assembled days across engines **before** scoring. That way the fit history, the warm-up count and the test days are all identical. Otherwise an engine with more history leaves warm-up sooner and fits better.
  3. Prices, costs, rule constants and the verdict code take no engine input. A test checks that two engines with identical forecasts give identical bets.
  4. The engine name and a sample fingerprint (a hash of slugs, runs and price files) are stamped in `summary.md`.
- **For future AI engines:**
  - Initial conditions must be what was operationally available then. ERA5 is a reanalysis produced days later, so it would leak.
  - The training data must end before 2026-04-03.
  - Compute time counts toward `available_at`.
  - The same coordinates go in.
- **Ensembles** produce their own probability distributions, not a point forecast. Feeding those into the rule would replace the v1 normal model, so that's a separately named rule version (user decision). Through this seam, an ensemble can only contribute a point forecast (for example, its mean or median) to the v1 model.
- **Comparing engines.** Use the paired log score on the common sample as the primary measure; profit is too noisy to rank engines. Confirm on a holdout reserved beforehand (F9).
- **Not as-issued.** The single-runs page calls the pre-2026 IFS HRES archive "Cycle 49R1 hindcasts". Those are reruns, not what was issued at the time, so don't use `ecmwf_ifs` for this window as if it were.

## F18. Small live vs backtest differences (minor, document)

- Live checks the 5-95c band on the ask (`live.py:88`). The backtest checks it on the mid (`backtest.py:113`).
- Live uses the event's fee rate (`live.py:87`). The backtest uses a constant 0.01 (`backtest.py:116`, `rule.py:14`), which is conservative if fees were lower earlier in 2026.
- The fee exponent is hard-coded to 1 (`rule.py:23`), which matches the fixture's `feeSchedule.exponent`.
- Write these down. No change needed.

---

## Review items, one by one

1. **Lookahead and leakage.**
   - Entry time (`forecasts.py:39-41`), run selection (`forecasts.py:44-47`, never later than entry − 8h, fallback only to older runs), the fit window (`backtest.py:89-94`, same series and station, `resolved_at < entry`), the entry price (`prices.py:20-23`, the fetch window ends at entry) and DST handling (`forecasts.py:54-67`, tested for 23 and 25-hour days) are correct. Half-hour time zones also work (Kolkata entry 12:30Z → 00Z run).
   - Problems: the outcome-dependent filter (F2), run availability (F4) and weak positive controls (F8).
2. **Forecast provenance.**
   - The single-runs API "lets you request the exact forecast issued at a specific initialisation time" and archives "at most one run per model every three hours" (open-meteo.com/en/docs/single-runs-api). The code correctly avoids the historical-forecast API ("Each run's first few hours are stitched...") and previous-runs (fixed lead offsets).
   - Unverified: the exact archive start for `ecmwf_ifs025` (the docs say "from 2nd of April 2026 for most models"), whether 2026 runs were archived live or backfilled, and whether Open-Meteo's processing changed during the year.
   - Open-Meteo picks a land grid cell with similar elevation and downscales to a 90 m elevation model (defaults, since `_fetch` passes neither option). That is the same every day, so bias absorbs it.
3. **Resolution matching.**
   - Outcomes come from `outcomePrices` (`events.py:83-86`), so settlement matches Polymarket by construction. Units, half-up rounding and open-ended buckets are right (`events.py:48-59`, `model.py:17-24`).
   - A station change restarts warm-up (fit per series and station, tested). Overlapping events: `arch-` twins are dropped only when there's exactly one non-arch event, and ambiguous ones are skipped (not outcome-dependent).
   - Problems: early closes (F2), drift in rule versions and possible NWS CLI standard-time days (F7), and dedupe (F12).
4. **Price and execution realism.**
   - Biggest sources of optimism, in order: mid vs ask on cheap or one-sided buckets combined with largest-edge selection (F1), stale or last-trade prices (F3), run availability (F4).
   - Depth doesn't matter at $2 but will at $20-100. Only `check` tests that.
5. **Model validity.** The math is sound. Convergence, bounds, outliers and small samples are in F10, and non-stationarity in F16.
6. **Selection effects.**
   - The early-close filter (F2) is the one that depends on outcomes. Failed downloads drop the most recent months (F5).
   - The arch-twin rule, the 5-95c band and the sum check don't depend on outcomes.
   - Largest-edge selection inflates the **claimed** edge (the `edge` column), not the realised profit. Realised profit is honest **only if** prices are realistic, which is exactly where F1 and F3 bite.
7. **Statistics.** The date-clustered ratio bootstrap is implemented correctly (`summary.py:46-49`), but the unit is too small (F6). The verdict table is applied as the spec says (F6). Power is in F11.
8. **Missing diagnostics.** See F9.
9. **Engine-agnostic design.** See F17.
10. **Test and code health.**
    - Silent failures (F5), ignored optimizer status (F10), iteration order (F14), GMT assumptions (F15), the pytest path (F13), dedupe (F12).
    - Price files with empty token histories are cached permanently (F5).
    - `stations.py:40` zips the time-zone reply with the codes; a short reply would leave codes cached as `None` for good. That shows up as "station not found" in the funnel, so it is visible.

## Checked and sound (don't redo)

- `entry_time` and `candidate_runs`, including DST and half-hour time zones; `daily_high` uses exactly the local day, 23 or 25 hours on DST days, and returns `None` on any null.
- `load_forecast` never reads a run newer than the first candidate. It stops at the first missing file rather than skipping to an older one, and only falls back past runs explicitly cached as unavailable.
- Fresh (under 24h) "not available" answers aren't cached (`forecasts.py:118`). Daily quota handling resumes cleanly.
- `price_at` uses `t <= entry`, and the fetch window ends at entry. The price cache is keyed by `entry_ts`.
- The fit window is `resolved_at < entry` within the same series and station. Warm-up needs 30 days, and a station change restarts it.
- The interval-censored MLE, °F→°C conversion of edges, open-ended buckets, and probabilities that sum to 1 over a contiguous bucket set.
- Contiguity and single-winner checks. The Yes token comes from `outcomes.index("Yes")`.
- `cost_per_share` and fee math (rate × p(1−p) at p = mid + added), `settle`, and the 4c rerun with picks redone.
- The cluster bootstrap of a ratio is implemented correctly with a fixed seed. Brier normalises mids per city-day.
- The verdict function matches the spec's table. The uncovered case is handled conservatively.
- Live: no bid counts as 0, consistent with history. `append_picks` is append-only with one comparable and one non-comparable pick per slug. `score` fills only `result`, `profit` and `scored_at`.

## Not verified (needs data or a different network)

- Whether whole events close early when the top bucket wins (F2). Needs the cache.
- The price-age distribution, and whether price history is the mid or the last trade when the spread is above 10c (F3). Needs the cache and a network that reaches Polymarket.
- The distribution of run availability lags for 00Z and 12Z runs (F4). Needs logging over time.
- Whether any events resolve on NWS CLI (F7). Needs the cache.
- The archive start of `ecmwf_ifs025` single runs and whether it was backfilled (provenance). Docs are silent.

Sources: [Open-Meteo single runs](https://open-meteo.com/en/docs/single-runs-api), [Open-Meteo ECMWF](https://open-meteo.com/en/docs/ecmwf-api), [Open-Meteo historical forecast](https://open-meteo.com/en/docs/historical-forecast-api), [Open-Meteo previous runs](https://open-meteo.com/en/docs/previous-runs-api), model metadata `https://api.open-meteo.com/data/ecmwf_ifs025/static/meta.json`.

# Review 04: independent check of the harness fixes

**Verdict: Fix first.** The harness logic is sound. The rule and model are untouched, I found no leak and no new outcome-dependent filter (the only one left is the pre-existing "no single winner" skip, R9), blindness holds, and all 15 of the plan's mutations are caught. But two **test-only** problems will turn the suite red on the Windows PC, which is where the unseal has to happen (`data/` lives there):
- the golden test's 1e-9 tolerance fails under one-ULP float noise
- a datacheck test writes a Windows path into a TOML string

Neither fix touches the rule, the model, the caches or the paper log.

Date: 2026-12-09. Reviewer: Agent 1, on the Mac.

## What I did and didn't do

- **Commits reviewed:** `1a2c480` to `1cc2b76` (`git diff 1a2c480^..1cc2b76`), plus the docs commits after them.
- **Concurrent work:** while I worked, another session pushed `fcef687` and `61aa767` (ROADMAP.md only, no `src/` or `tests/` changes). HEAD at review time was `61aa767`.
- **Suite:** `uv run pytest` gives **302 passed** in about 17s. On this Mac, `python -c` and `pmscan` need `PYTHONPATH=src` because the hidden `.pth` came back; pytest is unaffected.
- **Blind.** I ran no `backtest`, `scan` or `check`. `data/` here holds only one scan's `raw/meta.json`: there is no `data/cache/`, `data/backtest/` or `paper.csv`, so `datacheck` had nothing to read. I made no network calls.
- **Mutation testing:** each mutation ran on a scratch copy of `src/` against three targets: `test_leaks.py`, `test_golden.py` and the full suite.
  - The runner passes `-o pythonpath=<copy>/src` and pre-creates `--basetemp`.
  - It has a pattern-miss guard, a no-op control (M0) and an import sentinel (MX: `raise ImportError` at the top of the copied `backtest.py`). MX erroring in every target is what proves the mutated copy, not the repo's `src`, was the one imported.
  - The runner is in `agent2-prompt.md`, so it survives this session.
- **Hand checks:** I recomputed the diagnostics on small hand-made inputs and tried to break the incomplete-data gate with partial caches. Both used scratch scripts that import the real code read-only.

Severity:
- **Critical:** could flip the verdict or make it unreadable.
- **Important:** blocks or misleads the unseal.
- **Minor:** hygiene or extra safety.

## Ranked findings

**Critical: none.**

| # | Severity | Finding |
|---|---|---|
| R1 | important (blocks) | Golden test tolerance is too tight for another OS; it fails under 1e-15 noise |
| R2 | important (blocks) | `test_datacheck.py` writes a Windows path into a TOML basic string; it fails on Windows |
| R3 | important if datacheck shows it | A5 moved the price-file lookup for events whose payload `seriesSlug` differs from the requested series |
| R4 | minor | The held-back ("Incomplete data") summary still prints the bet count |
| R5 | minor | Four mutations survive the whole suite (N4, N7, N15, N27) |
| R6 | minor | Price files with holes never trip "Incomplete" and aren't shown in summary.md |
| R7 | minor | "station not found" / "no station" never trip "Incomplete" |
| R8 | minor | The independent leak test has no °F city and no early-close day |
| R9 | note | "no single winner" is still an outcome-keyed skip (pre-existing) |

---

### R1. Golden tolerance is too tight for another OS (important, blocks)

**Evidence**
- `tests/weather/test_golden.py:158-159`: floats compare with `rel=1e-9, abs=1e-12`, and `:178-180` apply that to `bias`, `sigma` and `probs`.
- Mutation N34 multiplies the negative log-likelihood by `(1 + 1e-15)`, about one ULP. The golden test fails in both worlds.
- Measured drift with picks unchanged in every case:

  | perturbation | max \|Δ bias\| | max \|Δ sigma\| | max \|Δ prob\| | picks |
  |---|---|---|---|---|
  | NLL × (1+1e-15) | 9.0e-8 | 6.2e-8 | 2.2e-8 | identical |
  | NLL × (1+1e-12) | 8.9e-8 | 4.3e-8 | 1.7e-8 | identical |
  | NLL × (1+1e-9) | 1.3e-7 | 6.9e-8 | 3.1e-8 | identical |
  | START jitter 1e-9 | 1.1e-7 | 6.4e-8 | 2.8e-8 | identical |
  | START jitter 1e-6 | 1.6e-7 | 6.1e-8 | 3.5e-8 | identical |

- Why the drift is so large: L-BFGS-B uses finite-difference gradients and stops on `ftol`/`gtol`, so ULP-level differences in `log`, `sum` or `ndtr` move the stopping point by about 1e-7. The Mac is arm64. The PC runs Windows, probably on x86-64, with a different compiler, numpy build and SIMD paths. ULP differences there are close to certain.
- The golden picks have room to spare. The smallest gap between the best edge and the 3c bar is **6.7e-4**, and between the best and second-best edge it is **7.9e-4** (both in world b).
- `AGENTS.md:30` calls such differences "last-digit differences in bias/sigma". The real failure will be about 1e-7 in bias, sigma **and** probabilities. An agent on the PC could read that as a rule change and stop.

**Why it matters.** The golden test is the check that "frozen means frozen". If it goes red on the PC just before the `harness-v1` tag, nobody can tell noise from a real change without an investigation.

**How to verify:** apply N34, N35 and N40 and rerun `test_golden.py`.

**Fix (test only; the JSON stays untouched)**
- Compare `bias`, `sigma`, `probs`, the bet's `prob` and `edge` with `abs=1e-5`. That is about 60× the worst drift measured and about 60× below the smallest pick margin.
- Keep exact checks for:
  - slug sets and `n_past`
  - `bucket`, `won`, `run`, `entry`, `target`
  - `mid`, `cost`, `profit` and `high_c`, which come from cached inputs and Decimal fee math and are platform-stable
- Before settling on the number, rerun the perturbation table above. Afterwards:
  - N34, N35 and N40 must pass the golden test
  - every semantic mutation it caught before must still fail it
- Reword `AGENTS.md:30` and the test's docstring to match.

### R2. The datacheck CLI test can't run on Windows (important, blocks)

**Evidence.** `tests/weather/test_datacheck.py:129` writes `cache_dir = "{w["cache_dir"]}"` into a TOML basic string. On Windows that is `C:\Users\...`, and `\U` starts a unicode escape. I simulated it: `tomllib.loads('[weather]\ncache_dir = "C:\\Users\\RUNNER~1\\AppData\\..."')` raises `TOMLDecodeError: Invalid hex value`.

This is the only test that writes a TOML file. Every other path in the code and tests goes through `pathlib`.

**Why it matters.** The suite goes red on the machine where the unseal happens. A red suite right before tagging `harness-v1` means the pre-unseal check can't be read as "nothing changed".

**How to verify.** Run the `tomllib` snippet above on any machine, or `uv run pytest tests/weather/test_datacheck.py` on the PC.

**Fix.**
- Write the path with `Path(...).as_posix()`, or as a TOML literal string (single quotes).
- Add a regression test that builds the TOML line from a `PureWindowsPath(r"C:\Users\x\AppData\Local\Temp\data\cache")` and parses it with `tomllib`.

### R3. A5 moved the price-file lookup for some events (important only if datacheck shows any)

**Evidence**
- `events.py:94`: `event_series` now prefers the requested slug over the payload's `seriesSlug`.
- `prices.py:31-32`: price files live at `prices/<cd.series>/<target>.json`.
- On the PC, prices were downloaded before A5, under the **payload** slug. For any event whose payload slug differs from the series file it's saved in, the cached file is no longer found. The day then counts as "price files not downloaded", so the result is "Incomplete data, no verdict". Retrying means `pmscan backtest` refetches those files, which needs a network that reaches Polymarket.
- `datacheck` reports the count: "Events whose own seriesSlug differs from the series file they were saved in" (`datacheck.py:232-247`).
- A mismatch is probably rare (Gamma was asked for that very series), but nobody has checked.

**Why it matters.** A refetch is a new data vintage, taken months later, of the prices the rule reads. It also needs the right network. The old files are already on disk.

**Fix (conditional, don't do it before the number is known).** If datacheck's line isn't "none", add a read-side fallback:
- Look up `prices/<requested>/<target>.json` first.
- If it's missing, use `prices/<payload seriesSlug>/<target>.json`.
- Downloads still write to the new path.

The layout doesn't change, no file moves, and the golden test stays green. Prefer this to a refetch.

### R4. The held-back summary still shows the bet count (minor)

**Evidence.**
- `commands.py:83` puts `("bets at 2c added cost", len(bets))` into the funnel.
- The INCOMPLETE branch of `write_summary` (`summary.py:204-219`) prints the whole funnel.
- With one price file deleted, the held-back summary showed `| bets at 2c added cost | 8 |`. Everything else that's a result is held back: profit, win rate, Brier, tables and diagnostics. The only "profit" string left is in the Limits text.
- So 03's claim that the gate "holds back all results" is true except for this one row.

**Why it matters.** It's small: it says how often the model disagreed with the market by 3c or more, not whether that made money. But the point of the gate is that a partial run shows no output of the rule.

**How to verify.** Delete one price file in `test_backtest`'s synthetic world, run `commands.run_rule`, and search the summary for `bets at`.

**Fix.**
- In the INCOMPLETE branch, drop the "bets at ..." row. The test-days count is a sample size and can stay.
- Test: the held-back summary has no `bets at`; a complete one still does.

### R5. Four mutations survive the whole suite (minor)

| mutation | what it breaks | harm today | test to add |
|---|---|---|---|
| N4 | `load_price_points` ignores a price file whose `entry_ts` differs (`prices.py:79`) | none today (entry is deterministic) but it's the guard if entry timing ever changes | a file with a different `entry_ts` counts as not downloaded |
| N7 | fit uses `resolved_at <= entry` instead of `<` (`backtest.py:122`) | only a day resolving at exactly entry, to the second | in `test_leaks.py`'s boundary test, a day resolved **exactly** at X's entry must not count |
| N15 | `choose` breaks exact ties toward the last bucket | none (exact float ties at the max edge are measure-zero) | optional: pin the lower-index tie in `test_rule.py`; no code change, `choose` is frozen |
| N27 | `cluster_range` stops sorting clusters (`summary.py:48`) | Monte Carlo noise in the spec's range | `test_ranges_dont_depend_on_bet_order` (`test_summary.py:78`) can't see this: its clusters take only two values, so any permutation gives the same percentiles. Use continuous random profits |

Related: N37 (`MIN_PRICE` 6c) and N38 (sum band 0.95-1.05) are caught only by `test_rule.py`'s literal tests, because no golden day sits near those edges. That's acceptable; just be aware of it.

### R6. Price-file holes are silent in summary.md (minor)

**Evidence.**
- `prices.py:52-58` caches a file even if some tokens came back with no history, and it's never refetched.
- Those days are skipped as "no price at entry" (`backtest.py:130-132`), and the verdict is still given. My partial-cache test, "one token with empty history", got a full verdict.
- `datacheck` counts these files under "Price files with holes".

**Why it matters, and why it's minor.** Whether a bucket had a price at entry is decided before entry, so the skip isn't outcome-dependent, unless a bucket's market was created after entry. If a download glitch caused the holes, they are random.

**Fix (optional).**
- Print the hole count in summary.md's data section, for information only.
- In datacheck, break "no price at entry" days down by winning-bucket position, the same way as the early-close table. That shows the skip doesn't lean toward one end.
- Making holes trip "Incomplete" would be a user decision.

### R7. A missing station never trips "Incomplete" (minor)

**Evidence.** `stations.py:40-43`: a short time-zone reply, or a code aviationweather doesn't know, is cached as `null` for good, and `assemble` then counts "station not found" (`backtest.py:66-68`). A whole city could drop out, and the only sign is a funnel row.

**Why it matters.** A city missing for good isn't a download gap, so the verdict still comes out, on a smaller sample than the one the rule was fixed for. It's minor because the cause is decided before any outcome and it shows in the funnel.

**How to verify.** On the PC, read datacheck's funnel rows "station not found" and "no station", and the `null` entries in `data/cache/stations.json`.

**Fix.** None needed in code. Add it to what datacheck must answer: the "station not found" and "no station" rows should be zero or explained.

### R8. The independent leak test has no °F city and no early-close day (minor)

**Evidence.**
- N11 puts the old early-close filter back. It passes `test_leaks.py` and is caught only by `test_backtest.py`'s A3 tests.
- N12 converts the winner's °F edges twice. It passes `test_leaks.py` and is caught only by the golden test.
- So the outcome-dependent-filter class and the unit class are guarded only by tests that use the code's own clock.

**Why it matters.** `test_leaks.py` is the one test that doesn't trust the code under test. F2, the one critical bug this harness had, belongs to the early-close class, and the leak test can't see that class at all.

**How to verify.** Apply N11 and N12 with the runner in `agent2-prompt.md`, then run `tests/weather/test_leaks.py`. Both pass today.

**Fix (optional).** Add a small test to `test_leaks.py`, using its literal clock: a day that closed at 15:00 local on its own target day, with the top bucket won, is still a test day, and it counts in the next day's fit. N11 must fail it. A °F city in the leak world is a nice-to-have.

### R9. "no single winner" is still keyed on the outcome (note, pre-existing)

`events.py:85-87` and `:165-166` skip closed events whose `outcomePrices` aren't exactly 0/1, or that have no single winner. That is the only eligibility check left that reads outcomes.
- It catches unresolved, voided or disputed events.
- Disputes are likelier near a bucket edge, which is also where the model and the market are least sure.
- It's visible in the funnel ("no single winner"). Datacheck should show it's small.
- No code change.

---

## Checked and sound

1. **Frozen means frozen.**
   - `git diff 1a2c480^..HEAD -- src/pmscan/weather/rule.py` is empty.
   - `model.py`: `fit` is now `fit_info`'s first two numbers with the same `minimize` call (`model.py:30-50`); `bucket_probs` is unchanged.
   - `forecasts.py`: `run_path` and the cache layout are unchanged. `load_forecast` is rewritten through `_lookup` but returns the same thing, and `forecast_status` shares `_lookup`, so they can't disagree. The only download change is the C5 guard, which raises before anything is cached (`forecasts.py:109-112`).
   - `prices.py`: `price_at` keeps the `t <= entry_ts` rule through `point_at`, and the `_path` layout is unchanged.
   - `live.py`: `COLUMNS`, `append_picks` and `score` are unchanged; only `log_run_availability` was added (`live.py:46-55`).
2. **The golden test is honest.**
   - `golden_bets.json` and `test_golden.py` each have exactly one commit, `6ebc020`. It comes right after A0 (`1a2c480`, pytest config only) and before A2, A3 and everything else. It was never regenerated.
   - The test compares slug sets, `n_past`, the bucket labels of picks at 2c and 4c, and values. In world b, 2c and 4c give different bet sets (38 vs 28), and 2 scored days have no bet.
   - Semantic mutations fail it: warm-up off by one, pooled stations, double °F conversion, `MIN_EDGE`, fee rate, cost at the wrong added cost, and the run and price mutations.
   - Its only problem is R1.
3. **A3 is right and complete.**
   - `backtest.py:70` skips `resolved_at <= entry`; `_day_end` is now used only by datacheck.
   - The fit window is still `resolved_at < d.entry`, same series and station (`backtest.py:119-123`).
   - Grepping `src/` for `won`, `resolved_at`, `closedTime`, `outcomePrices` and `winner` finds no other eligibility check keyed on outcomes, apart from R9. The rest is settlement, scoring and diagnostics.
   - An early-closed day joins the next day's fit only once its outcome was public, so the rule as written is followed.
   - `live.check` inherits the same `assemble`, and its fit uses `resolved_at < now`.
4. **Blindness holds.**
   - `datacheck` never builds an `Http`, and the CLI passes it none (`cli.py:110-115`). It imports no `score_days`, `fit` or `place_bets` (`datacheck.py:15-21`), and its forbidden-word test covers profit, Brier, verdict, win rate, log score and "bets".
   - I tried to break the gate in seven ways:

     | partial cache | held back? |
     |---|---|
     | forecast missing on a test day | yes |
     | forecast missing on a warm-up day | yes |
     | one price file missing | yes |
     | price file with the wrong `entry_ts` | yes |
     | a failed-download count | yes |
     | all runs unavailable at source | no: verdict given, which is correct (missing at source isn't a download gap) |
     | one token with empty history | no: verdict given (R6) |

   - Every held-back case deleted the stale `bets.csv`, `bets_4c.csv` and `buckets.csv`. The only leftover rule output is R4.
5. **The leak tests catch leaks.**
   - All 15 plan mutations (M1-M12, M7a-d) fail `test_leaks.py`, matching 03's table exactly. M0 is clean and MX errors.
   - Of my new mutations, these leak-class ones are caught by `test_leaks.py`: N1, N2, N5, N6, N8, N9, N10 and N30.
   - Full table below.
6. **The new diagnostics are correct.** Hand-checked on small inputs:
   - band edges, including 95c in the top band
   - break-even interpolation: +0.30 at 2c and −0.10 at 3c gives 2.75c
   - the cheap bound: a 6c win at 12c + fee gives $6.2606 per bet; I matched it to 1e-9
   - calibration bins: 1.0 lands in the last bin and every row is counted once
   - log score with the 1e-6 clip
   - paired Brier and log means
   - `cluster_range` against a plain loop on the same RNG stream: identical
   - ISO weeks across Monday and the new year
   - `spread_by_band` on hand-made books: no-bid counted as 0, no-ask skipped

   The placebo (`diagnostics.py:310-324`):
   - is a permutation within each (series, station), and each group keeps its own multiset of highs
   - changes only `high_c`; prices, outcomes, timing and runs stay put
   - doesn't depend on input order, and refits bias and sigma

   None of these feed the verdict: `headline` reads only `bets`, `bets_4c` and `missing` (`summary.py:90-95`).
7. **The engine seam is fair.**
   - `engine_high` raises `LookaheadError` when `available_at > entry` (`engines.py:103`). N18 and N31 are caught.
   - `common_days` intersects slugs **before** `score_days` (`commands.py:93-95`, `backtest.py:89-95`), so `n_past` and warm-up skips match (`test_engines.py:133`).
   - Identical forecasts give identical bets (`:149`).
   - `EcmwfLag24` loads exactly the run allowed for D−1, never a newer one, and its `available_at` is at or before D−1's entry (`:170`). N17 is caught.
8. **Windows.**
   - Every `open`, `read_text` and `write_text` in `src/` and `tests/` passes `encoding=`, except `config.py`, which opens `"rb"` for `tomllib` as it should. CSVs are `utf-8-sig`.
   - Paths go through `pathlib`, and cache file names have no colons.
   - `cli.main` reconfigures stdout to UTF-8; `tzdata` is a dependency; `git` is optional in `provenance.py`.
   - Problems: R1 and R2 only.
   - Watch on the PC: if the summary's stamp says "with uncommitted changes" right after a pull, run `git status`. Line-ending renormalisation is the likely cause, not code.
9. **Summary vs reality.** 15 claims in `03-implementation-summary.md` checked:

   | claim | result |
   |---|---|
   | 302 tests | true |
   | A0 `pythonpath` | true |
   | A1 golden before any change, never regenerated | true |
   | A1 world contents (°C/°F, station change, fallback, sum-off day, missing file, no-bet days, 2c ≠ 4c) | true |
   | A2 five cities, independent clock, spikes, fallbacks, boundary days at X−3/X−2 | true |
   | A3 filter replaced, plan amendment added | true |
   | A4 holds back **all** results and deletes stale CSVs | true except R4 |
   | A5 tags in memory, cache files untouched | true (`events.py:229-242`) |
   | B3 `converged` also needs `nit > 0` | true |
   | B5 cycle split at 2026-05-12 06Z | true |
   | B6 any error is one warning line | true (`except Exception`) |
   | C4 stamp contents | true |
   | C5 raises `RequestFailed`, counted as failed, nothing cached | true |
   | "no pattern needed updating after C1" | true (no pattern misses) |
   | mutation table | reproduced exactly |

## Mutation results

Targets: `leaks` = `tests/weather/test_leaks.py` (14 tests), `golden` = `tests/weather/test_golden.py` (2), `all` = full suite (302). F = failed, E = errors, "pass" = not caught.

**Controls and the plan's list**

| | leaks | golden | all |
|---|---|---|---|
| M0 no-op | 14 pass | 2 pass | 302 pass |
| MX import sentinel | 1 E | 1 E | 10 E |
| M1 lead 8→2 | 8 F | 2 F | 26 F |
| M2 lead 8→5 | 7 F | 2 F | 24 F |
| M3 price ignores entry | 2 F | 2 F | 13 F, 13 E |
| M4 price +59 min | 2 F | 2 F | 12 F, 13 E |
| M5 fit uses all days | 7 F | 2 F | 17 F |
| M6 fit by target date | 7 F | 2 F | 16 F |
| M7a fit +1h | 5 F | pass | 5 F |
| M7b fit +6h | 5 F | pass | 5 F |
| M7c fit +12h | 7 F | 2 F | 9 F |
| M7d fit by UTC date | 7 F | 2 F | 9 F |
| M8 fit includes the day | 7 F | 2 F | 15 F |
| M9 entry on target day | 9 F | 2 F | 41 F, 13 E |
| M10 newer run first | 9 F | 2 F | 47 F, 13 E |
| M11 UTC day window | 2 F | pass | 5 F |
| M12 entry 18→20 | 8 F | 2 F | 13 F |

**New mutations**

| | leaks | golden | all |
|---|---|---|---|
| N1 price point exactly at entry excluded | 4 F | 2 F | 8 F |
| N2 oldest point in the window, not the latest | 8 F | 2 F | 14 F |
| N3 price fetch window ends entry+1h | pass | pass | 1 F (harmless: `point_at` filters) |
| N4 price file `entry_ts` check off | pass | pass | **pass** (R5) |
| N5 warm-up 29 days | 1 F | 2 F | 8 F |
| N6 warm-up 31 days | 1 F | 2 F | 8 F |
| N7 fit `<=` entry | pass | pass | **pass** (R5) |
| N8 day window ends 1h late | 1 F | pass | 4 F |
| N9 day window starts 1h early | 2 F | pass | 4 F |
| N10 days the top bucket won dropped at scoring | 1 F | pass | 2 F |
| N11 old early-close filter put back | pass | pass | 3 F (R8) |
| N12 winner °F→°C twice | pass | 1 F | 1 F (R8) |
| N13 bucket edges °F→°C twice | pass | 1 F | 5 F |
| N14 fit pools stations in a series | pass | 1 F | 2 F |
| N15 `choose` ties go to the last bucket | pass | pass | **pass** (R5, harmless) |
| N16 bet cost always at 2c | pass | 2 F | 2 F |
| N17 lag-24 engine without the lag | pass | pass | 3 F |
| N18 `LookaheadError` check off | pass | pass | 1 F |
| N19 `common_days` union | pass | pass | 2 F |
| N20 "not downloaded" reported as unavailable | pass | pass | 5 F |
| N21 missing count ignores price files | pass | pass | 1 F |
| N22 incomplete gate off | pass | pass | 2 F |
| N23 stale CSVs kept | pass | pass | 1 F |
| N24 placebo shuffles across cities | pass | pass | 1 F |
| N25 placebo not shuffled | pass | pass | 2 F |
| N26 cheap bound at mid, not 2 × mid | pass | pass | 1 F |
| N27 bootstrap clusters unsorted | pass | pass | **pass** (R5) |
| N28 closed filter `<` entry | pass | pass | 1 F |
| N29 closed filter off | pass | pass | 3 F |
| N30 prices loaded for entry+1h | 8 F | 2 F | 27 F, 13 E |
| N31 lookahead check with 6h slack | pass | pass | 1 F |
| N32 default engine `available_at = run` | pass | pass | 1 F |
| N33 every fit "converged" | pass | pass | 1 F |
| N34 NLL × (1+1e-15), float noise | pass | **2 F** | 2 F (R1: should pass) |
| N35 NLL × (1+1e-13), float noise | pass | **2 F** | 2 F (R1) |
| N36 `MIN_EDGE` 3.1c | pass | 1 F | 2 F |
| N37 `MIN_PRICE` 6c | pass | pass | 2 F (test_rule only) |
| N38 sum band 0.95-1.05 | pass | pass | 1 F (test_rule only) |
| N39 `FEE_RATE` 0 | pass | 2 F | 3 F |
| N40 NLL × (1+1e-12), float noise | pass | **2 F** | 2 F (R1) |
| N41 probs × (1+1e-15), float noise | pass | pass | pass (as it should) |

## Still unverified (needs `data/cache/` on the PC or a network that reaches Polymarket)

`datacheck` on the PC should answer these before the unseal:
- **F2:** early-close days by winning bucket ("Early closes", row "old filter dropped"). It shows how much A3 changes the sample.
- **F3:**
  - Price-age shares over 1h, 3h and 6h ("Price age at entry").
  - Unknowable without a network that reaches Polymarket: whether price history is the mid or the last trade when the spread is over 10c. That means comparing `check`'s saved books with `prices-history`.
- **F5 and R6:** coverage by month, anything "not downloaded", and price files with holes.
- **F7:** resolution sources by month. Any `nws-cli` means decision U6 applies.
- **F4:** forecast run used (primary, −6h, −12h). The real run-availability lag only builds up in `data/cache/checks/run_availability.jsonl`, one line per `check`.
- **R3:** the "seriesSlug differs" line. It should be "none"; if not, fix R3 before the unseal.
- **R7:** the "station not found" and "no station" funnel rows. They should be zero or explained.
- **R9:** the "no single winner" funnel row. It should be small.

Needs a network that reaches Polymarket:
- **F1:** the real ask minus mid by mid band. The cost table fills in from saved `check` books and scanner parquet files. With none saved, it says "no saved books found".

Not knowable from here at all:
- whether the forecast download finished on the PC
- the archive start and backfill status of `ecmwf_ifs025` single runs

## Before the unseal (for the user)

1. Agent 2 lands R1 and R2, plus the minor items it takes on, from `docs/handoff/agent2-prompt.md`.
2. On the PC: `git pull`, `uv sync`, then `uv run pytest`. It must be green **on the PC**, since that's the only real test of R1 and R2. Then run `uv run pmscan datacheck` and check the lines in the section above.
3. Settle U2, U3, U6 and U7 from `03-implementation-summary.md`, and R3 if datacheck shows mismatches.
4. Tag `harness-v1`, then run `pmscan backtest` once.

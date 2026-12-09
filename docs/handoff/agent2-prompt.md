# Agent 2: small fixes from review 04, then unseal readiness

You are Agent 2 (Opus, extra high thinking). Agent 1 reviewed your harness fixes independently (`docs/handoff/04-review-findings.md`). **Verdict: fix first, but only for test and portability reasons.** The harness logic is sound: rule and model untouched, no leak and no new outcome-dependent filter found (the only one left is the pre-existing "no single winner" skip, R9), blindness holds, all 15 plan mutations caught. Two test problems will turn the suite red on the Windows PC, where the unseal has to happen, and a few small gaps are worth closing while you're there. Keep the scope small.

## Read first

1. `AGENTS.md`, `ROADMAP.md`
2. `docs/handoff/04-review-findings.md`: findings R1-R9, the mutation tables, the unverified list
3. `docs/handoff/03-implementation-summary.md`: your own summary, for context and the open user decisions U1-U8

## Hard rules

1. **Frozen.** Don't change any of these. Verify with `git diff` at the end.
   - the constants in `src/pmscan/weather/rule.py`, `cost_per_share`, `choose`, `settle`, `sum_ok`
   - the numbers `model.fit` / `fit_info` and `bucket_probs` return
   - the forecast cache layout `data/cache/forecasts/<station>/<run>.json` and the price cache layout `data/cache/prices/<series>/<target>.json`
   - `live.COLUMNS`, `append_picks`, `score`, or anything that rewrites `data/paper.csv`
2. **The golden fixture is never regenerated.** `tests/fixtures/weather/golden_bets.json` must have an empty diff at the end. Step 2 changes how the test *compares*, not what it compares against.
3. **`tests/weather/test_leaks.py` stays independent.** It keeps its literal 18:00 and 8h clock. Don't import `ENTRY_HOUR`, `RUN_LEAD_HOURS`, `MIN_PAST_DAYS`, `entry_time` or `candidate_runs` into it.
4. **Stay blind.**
   - Don't run `pmscan backtest`, `scan` or `check` for real. Don't open `data/backtest/*` or `data/paper.csv`.
   - If `data/cache/` exists on your machine, you may run `uv run pmscan datacheck`, and nothing else on real data.
5. **No network.** No downloads, no Open-Meteo or Polymarket calls outside mocked tests. Polymarket may be unreachable from this network; that's expected, don't work around it.
6. **Scope.**
   - Edit only what the steps below name, plus `AGENTS.md`, `ROADMAP.md` and your summary file.
   - Don't edit `docs/handoff/01`-`04` or this prompt.
   - Scratch scripts and mutated copies go in your scratchpad, never in the repo.
7. **Git.**
   - Work on `main`.
   - **Another session also pushes to `main`** (it added `ROADMAP.md`), so run `git pull --rebase` before every commit and push.
   - One or two commits per step, pushed right away.
   - Messages: short and plain, like a person wrote them. No AI attribution lines, no "Co-Authored-By". Commits are signed; don't pass `--no-gpg-sign`. Never force-push.
   - Pushing needs the `juanmendoza-dev` GitHub account. If a push returns 403, stop and tell the user; don't switch accounts or tokens. If `gh auth status` says the token is invalid but plain `git push` works, that's fine.
8. **macOS.** If `pmscan` or `python -c` can't import `pmscan`, use `PYTHONPATH=src uv run ...` (see `AGENTS.md`). pytest is unaffected.

## Steps

Run the full suite (`uv run pytest`) before every commit.

### Step 0. Baseline

- Run `git pull --rebase`, then `uv sync`, then `uv run pytest`. Expect 302 passed.
- Record the start commit: `git rev-parse HEAD`. Call it START.
- Save the runner from the appendix as `mut.py` in your scratchpad. Run it once from the repo root:

  ```
  uv run --frozen python <scratchpad>/mut.py > <scratchpad>/before.txt
  ```

  It should match the tables in 04: M0 clean, MX errors everywhere, no `PATTERN MISS`. If a pattern misses, the code moved: update the pattern so it hits the same logic, and say so in your summary.

### Step 1. Windows: the datacheck CLI test writes TOML Windows can't parse (R2)

- **Where:** `tests/weather/test_datacheck.py`, `test_cli_writes_the_report_next_to_the_cache`.
- **Problem:** it writes `cache_dir = "{...}"` as a TOML basic string. On Windows the path is `C:\Users\...`, and `\U` is a unicode escape, so `tomllib` raises `TOMLDecodeError`.
- **Fix:** write the path with `Path(...).as_posix()`, or as a TOML literal string (single quotes). Use a small helper in the test file.
- **Test:** the helper's output for `PureWindowsPath(r"C:\Users\x\AppData\Local\Temp\pytest-0\data\cache")` parses with `tomllib.loads` and gives back a path that `Path` accepts.
- Commit: `datacheck test: write the cache path so toml on windows can read it`

### Step 2. Golden test: tolerate optimizer noise, keep picks exact (R1)

**Measure first.** Run the drift mode of the runner:

```
MODE=drift uv run --frozen python <scratchpad>/mut.py N34 N35 N40 D1 D2
```

It prints the largest change in bias, sigma and probabilities against the JSON, and whether picks moved. Agent 1 measured at most 1.6e-7 (bias), 6.9e-8 (sigma) and 3.5e-8 (probs), with picks always identical. The smallest pick margin in the golden worlds is 6.7e-4.

**Change `test_golden.py` comparisons only:**
- `bias`, `sigma`, `probs`, and each bet's `prob` and `edge`: compare with `pytest.approx(x, abs=TOL)`. Use `TOL = 1e-5`, unless your measurement says otherwise. It must be at least 10× the worst drift you measured and at least 10× below 6.7e-4.
- Everything else stays exact, or at the current `rel=1e-9`:
  - the slug sets of `scored`, `bets_2c` and `bets_4c`
  - `n_past`, `bucket`, `won`, `run`, `entry`, `target`, `series`, `station`, `slug`
  - `mid`, `cost`, `profit`, `high_c`
- Don't touch the JSON, the worlds or the generator.

**Docs.**
- Update the module docstring.
- Replace `AGENTS.md`'s golden bullet (currently "Last-digit differences in bias/sigma only, on another OS, may be float noise") with something like: "The test allows optimizer noise (about 1e-7 across machines) in bias, sigma and probabilities. A failure now means a pick, a day or a value moved by more than noise: the rule's behaviour changed. Don't regenerate it to make it pass."

**Test.** Rerun the runner with `TARGETS=golden`:
- N34, N35, N40 and N41 must **pass** the golden test (float noise).
- Every mutation that failed `golden` in `before.txt` must **still fail** it. The noise ones are the exception.

Commits: `golden: allow optimizer noise in fitted values, picks still exact`, then `agents: what a golden failure on another machine means`

### Step 3. Held-back summary shows no bet count (R4)

- **Where:** in the "Incomplete data, no verdict" branch of `write_summary` (`summary.py:204-219`).
- **Change:** leave out the funnel row "bets at 2c added cost". It comes from `commands.py:83`. Keep every other funnel row, the missing table and coverage.
- **Test:** in `test_commands.py`, a held-back summary contains no `bets at`, and a complete one still does.
- Commit: `incomplete summary: leave out the bet count too`

### Step 4. Tests for the mutations nothing catches (R5)

Add each of these tests:

| test | what it checks | it must fail |
|---|---|---|
| **N4** (`test_prices.py`) | A price file whose `entry_ts` differs from the city-day's entry: `load_price_points` returns `None`. And through `assemble` / `score_days`, the day counts as "prices not downloaded", so the missing count is above zero. | N4 |
| **N7** (`test_leaks.py`, using its literal clock) | In the boundary test, or a new one next to it, a past day whose `resolved_at` equals X's entry **exactly** must not count in X's fit: `n_past` excludes it, and flipping its winner leaves X's probabilities unchanged. | N7, in `test_leaks.py` |
| **N27** (`test_summary.py`) | `test_ranges_dont_depend_on_bet_order` uses two cluster values, so any order gives the same percentiles. Use continuous, seeded random profits across many dates, so the order-invariance check means something. | N27 |
| **Optional, N15** (`test_rule.py`) | Pin that `choose` returns the lower index when two buckets have exactly equal edges. Test only: `choose` is frozen. | N15 |

One commit per test or one commit for all three: `tests for the price entry_ts guard, the exact-entry fit boundary and bootstrap order`

### Step 5 (optional, recommended). The leak test sees an early-close day (R8)

- **Where:** `test_leaks.py`, with its literal clock.
- **Test:** a day that closed at 15:00 local on its **own** target day, with the top bucket won, is
  - still a test day (scored)
  - counted in the next day's fit (`n_past` includes it)
  - and flipping its winner changes the next day's probabilities
- **Check:** N11 (the old early-close filter put back) must fail `test_leaks.py`.
- A °F city in the leak world is nice-to-have. Skip it if it makes the existing count assertions awkward.
- Commit: `leak test: a day that closed early still counts`

### Step 6 (optional). Price-file holes are visible (R6)

- `summary.md`'s data section: add a line for price files where some bucket has no history at all. Reuse `datacheck.price_file_holes`, or the same logic. It's for information only: it doesn't trip "Incomplete", and it shows in both the held-back and the full summary.
- `datacheck`: break the "no price at entry" days (file present, a bucket without a point at or before entry) down by winning-bucket position (lowest / middle / top), like the early-close table.
- Tests:
  - the counts on a synthetic cache
  - datacheck's forbidden-words test still passes (no profit, Brier, verdict, win rate, log score, bets)
- Commit: `show price files with holes, and which bucket won on unpriced days`

### Step 7 (conditional: skip unless the user says so). Price-file fallback for renamed series (R3)

Do this only if the user tells you, or `pmscan datacheck` on a machine with `data/cache/` shows, that "Events whose own seriesSlug differs from the series file they were saved in" is not "none".

- Add the payload's own `seriesSlug` to `CityDay` as an optional field.
- Reading prices: if `prices/<cd.series>/<target>.json` is missing, read `prices/<payload seriesSlug>/<target>.json`.
- Downloads keep writing to the new path. No files move. The layout is unchanged.
- Tests:
  - a file only at the old path is found
  - when both exist, the new path wins
  - golden and leak tests are unchanged
- Commit: `prices: read the old series folder when the new one has no file`

### Step 8. Docs and summary

- `AGENTS.md` "Current status": review 04 done; what's left before the unseal (the PC checklist below).
- `ROADMAP.md`:
  - tick Phase 2's "Independent review" and "Any fixes from that review" lines
  - update "Where we are right now"
  - add a progress-log line
  - don't paste any results
- Write `docs/handoff/05-implementation-summary.md` (see below).
- Commit: `summary of the review 04 fixes`

## Needs a user decision: don't implement

- U1-U8 from `03-implementation-summary.md`: price-aware v2 rule, verdict statistics, holdout, extra downloads, model v2 ideas, NWS CLI days, venue list, when to unseal.
- R3 (step 7), unless the user or datacheck says it's needed.
- Whether price-file holes (R6) should trip "Incomplete". Step 6 only shows them.
- Anything in `rule.py`. N15 gets a test at most, never a code change.

## Final checks (all must hold; paste the outputs into the summary)

1. `uv run pytest`: all green. Give the count (302 plus your new tests).
2. `git diff START..HEAD -- tests/fixtures/weather/golden_bets.json`: empty.
3. `git diff START..HEAD -- src/pmscan/weather/rule.py src/pmscan/weather/model.py src/pmscan/weather/forecasts.py src/pmscan/weather/live.py`: empty. Also `src/pmscan/weather/prices.py` and `events.py`, unless you did step 7.
4. `grep -nE "ENTRY_HOUR|RUN_LEAD_HOURS|MIN_PAST_DAYS|entry_time|candidate_runs" tests/weather/test_leaks.py`: no imports of these (comments are fine).
5. Rerun the whole mutation check: `uv run --frozen python <scratchpad>/mut.py > <scratchpad>/after.txt`.
   - M0 is all green, and MX errors in every target (this proves the copy is what's imported). No `PATTERN MISS`.
   - M1-M12, including M7a-d, each fail `leaks`.
   - N1, N2, N5, N6, N8, N9, N10 and N30 each fail `leaks`. So do N7, and N11 if you did step 5.
   - N4, N7 and N27 now fail `all`, and so does N15 if you added its test.
   - N34, N35, N40 and N41 pass `golden` and `all`.
   - Every mutation that failed `golden` in `before.txt`, except N34, N35 and N40, still fails it.
   - Every mutation that failed `all` in `before.txt` still fails it.

## Summary file: `docs/handoff/05-implementation-summary.md`

Short. Include:
- a step table: step, commit, what changed
- the drift you measured and the tolerance you picked
- the final pytest count
- the `after.txt` mutation output
- the diff checks
- anything you did differently from this prompt, and why

End with this checklist for the user on the PC:
1. `git pull`, `uv sync`, `uv run pytest`. It must be green **on the PC**: that is the real test of steps 1 and 2.
2. `uv run pmscan datacheck`. Check:
   - early closes by winning bucket
   - price-age shares
   - coverage by month and anything not downloaded
   - price files with holes
   - resolution sources (any `nws-cli`?)
   - forecast run used
   - the "seriesSlug differs" line (if not "none", step 7 is needed)
   - the "station not found" / "no station" and "no single winner" funnel rows

   Write the numbers in `ROADMAP.md`'s progress log.
3. Settle U2, U3, U6 and U7.
4. Tag `harness-v1`, then run `uv run pmscan backtest` once and read the verdict with the cost curve and placebo.

---

## Appendix: mutation runner

Save as `<scratchpad>/mut.py`. Run it from the repo root with `uv run --frozen python <scratchpad>/mut.py [names...]`; with no names, it runs all of them.

Environment variables:
- `TARGETS`: default `leaks,golden,all`
- `JOBS`: parallel runs, default 6
- `MODE=drift`: runs the golden drift measurement instead of pytest

How it works:
- Each mutation runs on a fresh copy of `src/`.
- `pytest` runs with `-o pythonpath=<copy>/src`, because `pyproject.toml`'s `pythonpath` would otherwise put the real `src` first, and the mutation would silently test unmutated code.
- Each run gets its own pre-created `--basetemp`.
- M0 is the no-op control, and MX the import sentinel.
- A pattern that doesn't match exactly once is reported as `PATTERN MISS` and not run.

```python
import os, shutil, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(os.environ.get("PMSCAN_REPO", os.getcwd())).resolve()
W = "pmscan/weather/"
NLL = "return -np.sum(np.log(np.maximum(p, 1e-12)))"
LOOKUP = ("    for run in candidate_runs(entry):\n        path = run_path(cache_dir, station, run)\n"
          "        if not path.exists():")
M = {
    "M0": [],
    "MX": [(W + "backtest.py", '"""Turn cached', 'raise ImportError("sentinel")\n"""Turn cached')],
    "M1": [(W + "rule.py", "RUN_LEAD_HOURS = 8", "RUN_LEAD_HOURS = 2")],
    "M2": [(W + "rule.py", "RUN_LEAD_HOURS = 8", "RUN_LEAD_HOURS = 5")],
    "M3": [(W + "prices.py", 'before = [pt for pt in points if pt["t"] <= entry_ts]', "before = list(points)")],
    "M4": [(W + "prices.py", 'before = [pt for pt in points if pt["t"] <= entry_ts]',
            'before = [pt for pt in points if pt["t"] <= entry_ts + 3599]')],
    "M5": [(W + "backtest.py", "p.cd.resolved_at is not None and p.cd.resolved_at < d.entry", "p.cd.resolved_at is not None")],
    "M6": [(W + "backtest.py", "if p.cd.resolved_at is not None and p.cd.resolved_at < d.entry", "if p.cd.target < d.cd.target")],
    "M7a": [(W + "backtest.py", "p.cd.resolved_at < d.entry", "p.cd.resolved_at < d.entry + timedelta(hours=1)")],
    "M7b": [(W + "backtest.py", "p.cd.resolved_at < d.entry", "p.cd.resolved_at < d.entry + timedelta(hours=6)")],
    "M7c": [(W + "backtest.py", "p.cd.resolved_at < d.entry", "p.cd.resolved_at < d.entry + timedelta(hours=12)")],
    "M7d": [(W + "backtest.py", "p.cd.resolved_at < d.entry", "p.cd.resolved_at.date() <= d.entry.date()")],
    "M8": [(W + "backtest.py", "p.cd.resolved_at is not None and p.cd.resolved_at < d.entry",
            "p.cd.resolved_at is not None and (p.cd.resolved_at < d.entry or p is d)")],
    "M9": [(W + "forecasts.py", "datetime.combine(target - timedelta(days=1), time(ENTRY_HOUR)", "datetime.combine(target, time(ENTRY_HOUR)")],
    "M10": [(W + "forecasts.py", LOOKUP, LOOKUP.replace("for run in candidate_runs(entry):",
             "for run in [candidate_runs(entry)[0] + timedelta(hours=6), *candidate_runs(entry)]:"))],
    "M11": [(W + "forecasts.py", "    zone = ZoneInfo(tz)\n    start", "    zone = UTC\n    start")],
    "M12": [(W + "rule.py", "ENTRY_HOUR = 18", "ENTRY_HOUR = 20")],
    "N1": [(W + "prices.py", 'before = [pt for pt in points if pt["t"] <= entry_ts]', 'before = [pt for pt in points if pt["t"] < entry_ts]')],
    "N2": [(W + "prices.py", 'return max(before, key=lambda pt: pt["t"]) if before else None',
            'return min(before, key=lambda pt: pt["t"]) if before else None')],
    "N3": [(W + "prices.py", '"end_ts": entry_ts,', '"end_ts": entry_ts + 3600,')],
    "N4": [(W + "prices.py", 'if body.get("entry_ts") != entry_ts:\n        return None', "if False:\n        return None")],
    "N5": [(W + "backtest.py", "if len(past) < MIN_PAST_DAYS:", "if len(past) < MIN_PAST_DAYS - 1:")],
    "N6": [(W + "backtest.py", "if len(past) < MIN_PAST_DAYS:", "if len(past) <= MIN_PAST_DAYS:")],
    "N7": [(W + "backtest.py", "p.cd.resolved_at < d.entry", "p.cd.resolved_at <= d.entry")],
    "N8": [(W + "forecasts.py", "end = datetime.combine(target + timedelta(days=1), time(0), tzinfo=zone).astimezone(UTC)",
            "end = datetime.combine(target + timedelta(days=1), time(0), tzinfo=zone).astimezone(UTC) + timedelta(hours=1)")],
    "N9": [(W + "forecasts.py", "start = datetime.combine(target, time(0), tzinfo=zone).astimezone(UTC)",
            "start = datetime.combine(target, time(0), tzinfo=zone).astimezone(UTC) - timedelta(hours=1)")],
    "N10": [(W + "backtest.py", "if not sum_ok(d.mids):", "if not sum_ok(d.mids) or d.cd.buckets[-1].won:")],
    "N11": [(W + "backtest.py", '            skips["closed at or before entry"] += 1\n            continue\n',
             '            skips["closed at or before entry"] += 1\n            continue\n'
             '        if cd.resolved_at is not None and cd.resolved_at < _day_end(cd, st.tz):\n'
             '            skips["closed before day ended"] += 1\n            continue\n')],
    "N12": [(W + "backtest.py", "return to_c(b.lo, b.unit), to_c(b.hi, b.unit)",
             "return to_c(to_c(b.lo, b.unit), b.unit), to_c(to_c(b.hi, b.unit), b.unit)")],
    "N13": [(W + "model.py", "lo = np.array([to_c(b.lo, b.unit) for b in buckets])",
             "lo = np.array([to_c(to_c(b.lo, b.unit), b.unit) for b in buckets])")],
    "N14": [(W + "backtest.py", "        groups[(d.cd.series, d.station.code)].append(d)", "        groups[(d.cd.series, '*')].append(d)"),
            (W + "backtest.py", "for p in groups[(d.cd.series, d.station.code)]", "for p in groups[(d.cd.series, '*')]")],
    "N15": [(W + "rule.py", "best = max(range(len(edges)), key=edges.__getitem__)",
             "best = max(reversed(range(len(edges))), key=edges.__getitem__)")],
    "N16": [(W + "backtest.py", "cost = cost_per_share(d.mids[i], added)", "cost = cost_per_share(d.mids[i], 0.02)")],
    "N17": [(W + "engines.py", "return entry_time(target - timedelta(days=1), station.tz)", "return entry_time(target, station.tz)")],
    "N18": [(W + "engines.py", "if fc.available_at > entry:", "if False:")],
    "N19": [(W + "backtest.py", "set.intersection(", "set.union(")],
    "N20": [(W + "forecasts.py", 'return "not downloaded", None, None', 'return "unavailable at source", None, None')],
    "N21": [(W + "commands.py", '"price files not downloaded": sum(1 for d in assembled if d.mids is None),',
             '"price files not downloaded": 0,')],
    "N22": [(W + "summary.py", "if is_incomplete(missing) and not allow_incomplete:", "if False:")],
    "N23": [(W + "summary.py", "(out_dir / name).unlink(missing_ok=True)", "pass")],
    "N24": [(W + "diagnostics.py", "groups[(d.cd.series, d.station.code)].append(i)", "groups[('all', '')].append(i)")],
    "N25": [(W + "diagnostics.py", "rng.shuffle(highs)", "pass")],
    "N26": [(W + "diagnostics.py", 'cost_per_share(2 * b["mid"], 0.0)', 'cost_per_share(b["mid"], 0.0)')],
    "N27": [(W + "summary.py", "for k in sorted(by_key)", "for k in by_key")],
    "N28": [(W + "backtest.py", "cd.resolved_at <= entry:", "cd.resolved_at < entry:")],
    "N29": [(W + "backtest.py", "if cd.resolved_at is not None and cd.resolved_at <= entry:", "if False:")],
    "N30": [(W + "backtest.py", "points = load_price_points(cache_dir, cd, entry)",
             "points = load_price_points(cache_dir, cd, entry + timedelta(hours=1))")],
    "N31": [(W + "engines.py", "if fc.available_at > entry:", "if fc.available_at > entry + timedelta(hours=6):")],
    "N32": [(W + "engines.py", "        return EngineForecast(run, run + timedelta(hours=RUN_LEAD_HOURS), hourly)\n\n"
             "    def status(self, station: Station, entry: datetime) -> str:\n"
             "        return forecast_status(self.cache_dir, station.code, entry)\n",
             "        return EngineForecast(run, run, hourly)\n\n"
             "    def status(self, station: Station, entry: datetime) -> str:\n"
             "        return forecast_status(self.cache_dir, station.code, entry)\n")],
    "N33": [(W + "model.py", "bool(res.success) and res.nit > 0", "True")],
    "N34": [(W + "model.py", NLL, NLL + " * (1 + 1e-15)")],
    "N35": [(W + "model.py", NLL, NLL + " * (1 + 1e-13)")],
    "N36": [(W + "rule.py", "MIN_EDGE = 0.03", "MIN_EDGE = 0.031")],
    "N37": [(W + "rule.py", "MIN_PRICE, MAX_PRICE = 0.05, 0.95", "MIN_PRICE, MAX_PRICE = 0.06, 0.95")],
    "N38": [(W + "rule.py", "SUM_MIN, SUM_MAX = 0.90, 1.10", "SUM_MIN, SUM_MAX = 0.95, 1.05")],
    "N39": [(W + "rule.py", "FEE_RATE = 0.01", "FEE_RATE = 0.0")],
    "N40": [(W + "model.py", NLL, NLL + " * (1 + 1e-12)")],
    "N41": [(W + "model.py", "return list(ndtr((hi - mu_c) / sigma_c) - ndtr((lo - mu_c) / sigma_c))",
             "return list((ndtr((hi - mu_c) / sigma_c) - ndtr((lo - mu_c) / sigma_c)) * (1 + 1e-15))")],
    # drift-only perturbations (MODE=drift): the optimizer starting a hair away from (0, 1.5)
    "D1": [(W + "model.py", "START = (0.0, 1.5)", "START = (1e-9, 1.5 + 1e-9)")],
    "D2": [(W + "model.py", "START = (0.0, 1.5)", "START = (1e-6, 1.5 - 1e-6)")],
}
TARGETS = {"leaks": ["tests/weather/test_leaks.py"], "golden": ["tests/weather/test_golden.py"], "all": ["tests"]}
DRIFT = '''
import json, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path.cwd() / "tests" / "weather"))
import test_golden as g
want = json.loads(g.GOLDEN.read_text(encoding="utf-8"))
for name in sorted(g.WORLDS):
    got, w = g.snapshot(Path(tempfile.mkdtemp()) / name), want[name]
    d = lambda k: max(abs(got["scored"][s][k] - w["scored"][s][k]) for s in w["scored"])
    dp = max(abs(a - b) for s in w["scored"] for a, b in zip(got["scored"][s]["probs"], w["scored"][s]["probs"]))
    same = all(set(got[x]) == set(w[x]) and all(got[x][s]["bucket"] == w[x][s]["bucket"] for s in w[x])
               for x in ("bets_2c", "bets_4c"))
    print(f"world {name}: bias {d('bias'):.1e} sigma {d('sigma'):.1e} probs {dp:.1e} picks identical {same}")
'''


def run(name, targets, mode):
    work = Path(tempfile.mkdtemp(prefix=f"mut-{name}-"))
    shutil.copytree(REPO / "src", work / "src", ignore=shutil.ignore_patterns("__pycache__"))
    for f, old, new in M[name]:
        p = work / "src" / f
        s = p.read_text(encoding="utf-8")
        if s.count(old) != 1:
            return f"[{name}] PATTERN MISS in {f} ({s.count(old)} matches)"
        p.write_text(s.replace(old, new), encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(work / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
    if mode == "drift":
        r = subprocess.run([sys.executable, "-c", DRIFT], cwd=REPO, env=env, capture_output=True, text=True)
        shutil.rmtree(work, ignore_errors=True)
        return f"[{name}] " + (r.stdout.strip().replace("\n", " | ") or r.stderr.strip()[-300:])
    (work / "tmp").mkdir()
    parts = []
    for t in targets:
        cmd = ["uv", "run", "--frozen", "pytest", "-q", "-p", "no:cacheprovider", "-o", f"pythonpath={work / 'src'}",
               f"--basetemp={work / 'tmp' / t}", *TARGETS[t]]
        out = subprocess.run(cmd, cwd=REPO, env=env, capture_output=True, text=True).stdout.strip().splitlines()
        parts.append(f"{t}: {(out[-1] if out else '(no output)').strip('= ')}")
    shutil.rmtree(work, ignore_errors=True)
    return f"[{name}] " + " | ".join(parts)


if __name__ == "__main__":
    mode = os.environ.get("MODE", "tests")
    names = sys.argv[1:] or [n for n in M if not n.startswith("D")]
    targets = os.environ.get("TARGETS", "leaks,golden,all").split(",")
    with ThreadPoolExecutor(max_workers=int(os.environ.get("JOBS", "6"))) as ex:
        for line in ex.map(lambda n: run(n, targets, mode), names):
            print(line, flush=True)
```

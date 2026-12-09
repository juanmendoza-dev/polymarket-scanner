# Summary 05: fixes from review 04

Date: 2026-12-09. Agent 2, on the Mac. Implements `docs/handoff/agent2-prompt.md` (findings R1-R9 are in `04-review-findings.md`). START was `79df585`. Suite: **312 tests** (302 + 10), all offline, green.

**Still blind.** No `backtest`, `scan` or `check` was run. Nothing in `data/backtest/` or `data/paper.csv` was opened. This Mac has **no `data/cache/`**, so `datacheck` couldn't run. No network calls outside mocked tests.

**Frozen things untouched.** `rule.py`, `model.py`, `forecasts.py`, `live.py`, `prices.py`, `events.py` and `golden_bets.json` have empty diffs since START (checks below).

## Steps

| step | commit | what changed |
|---|---|---|
| 0 | none | Baseline: 302 passed. `before.txt` mutation run matches 04's tables, no pattern misses. |
| 1 (R2) | `029f368` | `test_datacheck.py` writes the cache path with `as_posix()` through a `toml_path` helper. New test: a `PureWindowsPath(r"C:\Users\x\...\data\cache")` round-trips through `tomllib` back to the same path, and the old double-quoted form raises `TOMLDecodeError` (so the test really hits the bug). |
| 2 (R1) | `ad9ab4f` | `test_golden.py`: `bias`, `sigma`, `probs`, and a bet's `prob` and `edge` compare with `abs=1e-5`. Everything else is unchanged: slug sets, `n_past`, `bucket`, `won`, `run`, `entry`, `target`, `series`, `station`, `slug` exact; `mid`, `cost`, `profit`, `high_c` at `rel=1e-9`. Docstring says why. |
| 2 | `630d5ca` | `AGENTS.md`: what a golden failure on another machine means now. |
| 3 (R4) | `1722c1d` | The held-back summary drops the "bets at 2c added cost" funnel row. Everything else stays: the other funnel rows, the missing table, coverage and test days. Tests: held-back has no `bets at` but keeps the test-days row; complete still has it. |
| 4 (R5) | `2511d23` | **N4** (`test_prices.py`): a price file with another `entry_ts` gives `load_price_points` None; through `assemble`/`score_days` the day is "prices not downloaded" and `missing_counts` says 1. **N7** (`test_leaks.py`, literal clock): the boundary test adds W = X-4 resolved exactly at X's entry. `n_past` excludes it and flipping it leaves X's probabilities unchanged. **N27** (`test_summary.py`): the order test uses continuous seeded profits, 1-4 per date over 60 dates. |
| 4 (R5, optional) | `8a63056` | **N15** (`test_rule.py`): pins that an exact tie between two edges picks the lower index. `choose` is not touched. |
| 5 (R8) | `1ca2116` | `test_leaks.py` (literal clock, all 5 cities): day E closes at 15:00 local on its own target day with the top bucket won. It is still scored, the next day's `n_past` goes up by one, and with the same close time but the original winner, the next day's probabilities differ. |
| 6 (R6) | `9bef9b6` | `summary.md` data section (held-back and full): "Price files with holes (for information; they don't hold back the verdict): N of M ...", from `datacheck.price_file_holes`. `datacheck`: "no price at entry" days by winning-bucket position, next to all days with a price file (shares a row helper with the early-close table). Tests: counts on synthetic caches, the verdict is still given with a hole, and the forbidden-words test still passes. |
| 7 (R3) | skipped | No `data/cache/` here, so the "seriesSlug differs" count is unknown. The user didn't ask for it. Do it only if datacheck on the PC shows something other than "none". |
| 8 | this commit | `AGENTS.md` current status, `ROADMAP.md`, this file. |

## Golden tolerance

Measured with `MODE=drift` (each line is the worse of the two worlds):

```
[N34] NLL × (1+1e-15)   bias 9.0e-08 sigma 6.2e-08 probs 2.2e-08 picks identical
[N35] NLL × (1+1e-13)   bias 8.7e-08 sigma 5.7e-08 probs 2.1e-08 picks identical
[N40] NLL × (1+1e-12)   bias 8.9e-08 sigma 4.3e-08 probs 1.7e-08 picks identical
[N41] probs × (1+1e-15) bias 0       sigma 0       probs 4.4e-16 picks identical
[D1]  START + 1e-9      bias 1.1e-07 sigma 6.4e-08 probs 2.8e-08 picks identical
[D2]  START ± 1e-6      bias 1.6e-07 sigma 6.1e-08 probs 3.5e-08 picks identical
```

- Worst: 1.6e-7 (bias). I recomputed the closest calls in the golden worlds myself. Both are in world b: a best edge 6.7e-4 above the 3c bar, and a best edge 7.9e-4 ahead of the next bucket.
- **TOL = 1e-5**: about 60× the worst drift and about 67× below the closest call.
- Golden-only rerun after the change, compared with `before.txt`: only N34, N35 and N40 flipped from caught to not caught. N36 (`MIN_EDGE` 3.1c) still fails golden, through the exact slug-set check.

## Final checks

1. `uv run pytest`: **312 passed**.
2. `git diff 79df585..HEAD -- tests/fixtures/weather/golden_bets.json`: empty (0 lines).
3. `git diff 79df585..HEAD -- src/pmscan/weather/rule.py src/pmscan/weather/model.py src/pmscan/weather/forecasts.py src/pmscan/weather/live.py src/pmscan/weather/prices.py src/pmscan/weather/events.py`: empty (0 lines).
4. `grep -nE "ENTRY_HOUR|RUN_LEAD_HOURS|MIN_PAST_DAYS|entry_time|candidate_runs" tests/weather/test_leaks.py`: comments only.
   ```
   4:floored to 00/06/12/18Z. Both numbers are literals here on purpose; importing ENTRY_HOUR or RUN_LEAD_HOURS (or
   5:calling entry_time / candidate_runs) would let a wrong value shift the code and the world together.
   30:WARM_UP = 30  # the rule's MIN_PAST_DAYS, also written out on purpose
   ```
5. Mutation run (`after.txt`, at `9bef9b6`, timings removed). Targets: `leaks` 19 tests, `golden` 2, `all` 312.

```
[M0] leaks: 19 passed | golden: 2 passed | all: 312 passed
[MX] leaks: 1 error | golden: 1 error | all: 11 errors
[M1] leaks: 13 failed, 6 passed | golden: 2 failed | all: 31 failed, 281 passed
[M2] leaks: 11 failed, 8 passed | golden: 2 failed | all: 28 failed, 284 passed
[M3] leaks: 2 failed, 17 passed | golden: 2 failed | all: 14 failed, 285 passed, 13 errors
[M4] leaks: 2 failed, 17 passed | golden: 2 failed | all: 13 failed, 286 passed, 13 errors
[M5] leaks: 12 failed, 7 passed | golden: 2 failed | all: 23 failed, 289 passed
[M6] leaks: 12 failed, 7 passed | golden: 2 failed | all: 22 failed, 290 passed
[M7a] leaks: 5 failed, 14 passed | golden: 2 passed | all: 5 failed, 307 passed
[M7b] leaks: 5 failed, 14 passed | golden: 2 passed | all: 5 failed, 307 passed
[M7c] leaks: 12 failed, 7 passed | golden: 2 failed | all: 14 failed, 298 passed
[M7d] leaks: 11 failed, 8 passed | golden: 2 failed | all: 13 failed, 299 passed
[M8] leaks: 12 failed, 7 passed | golden: 2 failed | all: 21 failed, 291 passed
[M9] leaks: 14 failed, 5 passed | golden: 2 failed | all: 48 failed, 251 passed, 13 errors
[M10] leaks: 14 failed, 5 passed | golden: 2 failed | all: 55 failed, 244 passed, 13 errors
[M11] leaks: 2 failed, 17 passed | golden: 2 passed | all: 5 failed, 307 passed
[M12] leaks: 13 failed, 6 passed | golden: 2 failed | all: 18 failed, 294 passed
[N1] leaks: 9 failed, 10 passed | golden: 2 failed | all: 13 failed, 299 passed
[N2] leaks: 13 failed, 6 passed | golden: 2 failed | all: 19 failed, 293 passed
[N3] leaks: 19 passed | golden: 2 passed | all: 1 failed, 311 passed
[N4] leaks: 19 passed | golden: 2 passed | all: 1 failed, 311 passed
[N5] leaks: 1 failed, 18 passed | golden: 2 failed | all: 9 failed, 303 passed
[N6] leaks: 1 failed, 18 passed | golden: 2 failed | all: 9 failed, 303 passed
[N7] leaks: 5 failed, 14 passed | golden: 2 passed | all: 5 failed, 307 passed
[N8] leaks: 1 failed, 18 passed | golden: 2 passed | all: 4 failed, 308 passed
[N9] leaks: 2 failed, 17 passed | golden: 2 passed | all: 4 failed, 308 passed
[N10] leaks: 6 failed, 13 passed | golden: 2 passed | all: 7 failed, 305 passed
[N11] leaks: 5 failed, 14 passed | golden: 2 passed | all: 9 failed, 303 passed
[N12] leaks: 19 passed | golden: 1 failed, 1 passed | all: 1 failed, 311 passed
[N13] leaks: 19 passed | golden: 1 failed, 1 passed | all: 5 failed, 307 passed
[N14] leaks: 19 passed | golden: 1 failed, 1 passed | all: 2 failed, 310 passed
[N15] leaks: 19 passed | golden: 2 passed | all: 1 failed, 311 passed
[N16] leaks: 19 passed | golden: 2 failed | all: 2 failed, 310 passed
[N17] leaks: 19 passed | golden: 2 passed | all: 3 failed, 309 passed
[N18] leaks: 19 passed | golden: 2 passed | all: 1 failed, 311 passed
[N19] leaks: 19 passed | golden: 2 passed | all: 2 failed, 310 passed
[N20] leaks: 19 passed | golden: 2 passed | all: 6 failed, 306 passed
[N21] leaks: 19 passed | golden: 2 passed | all: 2 failed, 310 passed
[N22] leaks: 19 passed | golden: 2 passed | all: 3 failed, 309 passed
[N23] leaks: 19 passed | golden: 2 passed | all: 1 failed, 311 passed
[N24] leaks: 19 passed | golden: 2 passed | all: 1 failed, 311 passed
[N25] leaks: 19 passed | golden: 2 passed | all: 2 failed, 310 passed
[N26] leaks: 19 passed | golden: 2 passed | all: 1 failed, 311 passed
[N27] leaks: 19 passed | golden: 2 passed | all: 1 failed, 311 passed
[N28] leaks: 19 passed | golden: 2 passed | all: 1 failed, 311 passed
[N29] leaks: 19 passed | golden: 2 passed | all: 4 failed, 308 passed
[N30] leaks: 13 failed, 6 passed | golden: 2 failed | all: 35 failed, 264 passed, 13 errors
[N31] leaks: 19 passed | golden: 2 passed | all: 1 failed, 311 passed
[N32] leaks: 19 passed | golden: 2 passed | all: 1 failed, 311 passed
[N33] leaks: 19 passed | golden: 2 passed | all: 1 failed, 311 passed
[N34] leaks: 19 passed | golden: 2 passed | all: 312 passed
[N35] leaks: 19 passed | golden: 2 passed | all: 312 passed
[N36] leaks: 19 passed | golden: 1 failed, 1 passed | all: 2 failed, 310 passed
[N37] leaks: 19 passed | golden: 2 passed | all: 2 failed, 310 passed
[N38] leaks: 19 passed | golden: 2 passed | all: 1 failed, 311 passed
[N39] leaks: 19 passed | golden: 2 failed | all: 3 failed, 309 passed
[N40] leaks: 19 passed | golden: 2 passed | all: 312 passed
[N41] leaks: 19 passed | golden: 2 passed | all: 312 passed
```

The test counts moved because of the new tests, so I compared caught/not caught per (mutation, target) with a small script rather than by eye. Everything that changed between `before.txt` and `after.txt`:

```
N11   leaks   not caught -> caught
N15   all     not caught -> caught
N27   all     not caught -> caught
N34   all     caught -> not caught
N34   golden  caught -> not caught
N35   all     caught -> not caught
N35   golden  caught -> not caught
N4    all     not caught -> caught
N40   all     caught -> not caught
N40   golden  caught -> not caught
N7    all     not caught -> caught
N7    leaks   not caught -> caught
pattern misses in after: none
```

Against the prompt's list:
- M0 is clean, and MX errors in every target.
- M1-M12 and M7a-d all fail `leaks`.
- N1, N2, N5, N6, N8, N9, N10 and N30 fail `leaks`, and so do N7 and N11 now.
- N4, N7, N27 and N15 fail `all`.
- N34, N35, N40 and N41 pass `golden` and `all`.
- Nothing else lost a catch. N34, N35 and N40 used to fail `all` only through the golden test. That is the noise exception, so the "still fails `all`" check excludes them as well.

## Different from the prompt, and why

- **N7 uses X-4, not X-1.** The day that resolves at exactly X's entry is X-4 (`group[-9]`), added to the existing boundary test. X-1 resolving at 18:00 on its own target day would be an early close, which would mix this test up with N11. The test's own count (`resolved_at < entry`) catches N7, and so does the flip check.
- **N27 compares at `rel=1e-12`, not exactly.** With continuous profits, a date's total is summed in the order its bets arrive, so shuffling changes the last bit of the range even on unmutated code. Unsorted clusters (N27) change it in the second digit.
- **Step 5 has no °F city.** A °F city alone wouldn't catch N12: no leak test computes probabilities independently, and the before/after comparisons move together under a unit bug. The golden test still catches N12 and N13.
- **Step 6 touches `commands.py` too.** `run_rule` now computes `price_file_holes(cache, city_days)` and passes it to `write_summary` as `holes=`. That's the only change there; the funnel, `missing_counts` and everything N21 checks are unchanged.
- **Step 6 refactor.** The position table moved into a `_position_rows` helper in `datacheck.py`, shared by the early-close and unpriced tables. Its output is unchanged, and the existing datacheck test still checks it.
- **Step 7 skipped.** There's no cache here to read the "seriesSlug differs" line from.
- Scratch files (`mut.py`, `compare.py`, `before.txt`, `after.txt`, `margins.py`) stayed in the session scratchpad, not the repo. No runner pattern needed updating. The comparator is in the appendix so the check can be repeated.

## Checklist for the user on the PC

1. `git pull`, `uv sync`, `uv run pytest`. It must be green **on the PC**: that is the real test of steps 1 and 2 (TOML path, golden tolerance). If golden fails there, read the message: a fitted value off by more than 1e-5, or a changed pick or day, is a real change. Don't regenerate.
2. `uv run pmscan datacheck`. Check:
   - early closes by winning bucket
   - price-age shares
   - coverage by month and anything not downloaded
   - price files with holes, and the new "no price at entry" by winning bucket table
   - resolution sources (any `nws-cli`?)
   - forecast run used
   - the "seriesSlug differs" line (if not "none", step 7 is needed before the unseal)
   - the "station not found" / "no station" and "no single winner" funnel rows (should be zero or explained, and small)

   Write the numbers in `ROADMAP.md`'s progress log.
3. Settle U2, U3, U6 and U7.
4. Tag `harness-v1`, then run `uv run pmscan backtest` once and read the verdict with the cost curve and placebo.

---

## Appendix: comparator

`uv run --frozen python compare.py before.txt after.txt`. It reads two runner outputs and prints each (mutation, target) whose caught/not-caught status changed, plus any pattern misses.

```python
"""Compare two mutation runs by caught / not caught per (mutation, target). Prints only what changed."""
import re
import sys


def parse(path):
    out = {}
    for line in open(path, encoding="utf-8"):
        m = re.match(r"\[(\w+)\] (.*)", line.strip())
        if not m:
            continue
        name, rest = m.groups()
        if "PATTERN MISS" in rest:
            out[(name, "*")] = "PATTERN MISS"
            continue
        for part in rest.split(" | "):
            target, result = part.split(": ", 1)
            caught = bool(re.search(r"\b(failed|error|errors)\b", result))
            out[(name, target)] = "caught" if caught else "not caught"
    return out


before, after = parse(sys.argv[1]), parse(sys.argv[2])
changed = [(k, before.get(k), after.get(k)) for k in sorted(set(before) | set(after)) if before.get(k) != after.get(k)]
for (name, target), b, a in changed:
    print(f"{name:5} {target:7} {b} -> {a}")
if not changed:
    print("no changes")
misses = [k for k, v in after.items() if v == "PATTERN MISS"]
print(f"pattern misses in after: {misses or 'none'}")
```

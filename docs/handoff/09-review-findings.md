# Review 09: re-check of the review 07 fixes (research harness)

**Verdict: Fix first.** The fixes for 07's seven critical findings hold against the exploits I wrote for 07. #2 is the exception: the default `max_quote_age` closes it, but widening that argument opens it again. Two new problems reach a false `passes_bar` through the public API with honest-looking code:

- **A.** The week-cluster p-value is badly anti-conservative for favourite bets. A no-edge strategy that buys at 0.95 passes p ≤ 0.005 at 2.8-3.5 times the nominal rate, even with 26 weeks of data. That is H4's own territory.
- **B.** `max_quote_age` is a free argument of each run. Setting it to 2 days brings back 07's #2 exactly: a no-edge world passes the bar.

There are also 6 important findings and some minor ones. The new process isolation, the file locks and the chained logs work as described on macOS. Windows is still not run.

Date: 2026-12-10. Reviewer: Agent 1 (Opus), on the Mac. HEAD: `9b49ddd`. Fix range checked: `git diff a207f8a..HEAD -- src tests`.

## What I did

- **Read**: `AGENTS.md`, `docs/handoff/agents.md`, 07, 08, the whole diff, and all of `passes.py`, `harness.py`, `trials.py`, `holdout.py` and `strategy.py`.
- **Suite**: `uv run pytest` gives **413 passed** (46.5s). `tests/research` gives **101 passed** (26.5s). Both match 08.
- **Blind**: I didn't open `data/` and ran no `pmscan` command. Every probe used `make_world` or hand-built bets, in a copy of `src`, `tests` and `pyproject.toml` under this session's scratchpad. Each probe asserts that `pmscan.__file__` is the copy. Probe results are given as pass/fail, counts and p-values only.
- **Mutations**: run with 07's runner on fresh copies (details in "Mutations").

Severity: **critical** = a strategy or a search loop can get an answer it shouldn't, or a number is wrong. **Important** = weakens a guard or a test. **Minor** = hygiene.

## 07's critical findings, re-probed

| 07 # | original exploit, run against the new code | result |
|---|---|---|
| 1 | a strategy that raises when losing, five runs; an exception that won't unpickle | **closed**: 5 of 5 counted (`raised: TypeError`). A child killed with `os._exit` → `raised: ChildProcessError`. A hung child plus SIGINT to the parent only → `raised: KeyboardInterrupt` after 8s, no children left |
| 2 | `late` signal on `make_world(edge_sd=0)` | **closed at the default** (0 bets, 790 stale). **Open again with `max_quote_age=timedelta(days=2)`**: 790 bets, p = 1.5e-12, passes the bar, `placebo_problem` None. See B |
| 3 | settlement reads the strategy's order again | **closed** for the order object (`passes.py:42-50,62`). A new route through the stack: see E |
| 4 | class state / module cache / stack walk | **closed inside the child**: a stack walk in the child finds only the visible `Dataset` (latest train date 2026-06-19). Two new routes into the parent's data: see C and D |
| 5 | NaN in BH | **closed**: `trials.py:322-332` |
| 6 | anti-conservative p with few weeks | **closed for fair coins** (8 weeks: 0.051-0.057 at 0.05, matching 08's 0.058). **Not closed for skewed payoffs**: see A |
| 7 | working directory, caller's registry, spelling, alpha | **mostly closed**. One spelling route left: `H04` is its own family (F) |

## Findings

| # | severity | finding |
|---|---|---|
| A | critical | The p-value is anti-conservative for favourite (negative-skew) bets, worst at Bonferroni-sized bars |
| B | critical | `max_quote_age` is free for each run; widening it brings back 07 #2 |
| C | important | A strategy built holding the caller's `Dataset` carries the holdout rows into the isolated pass |
| D | important | `pickled()` runs strategy code (`__getstate__`) in the parent with `run`'s full `data` on the stack |
| E | important | A strategy can reach `decide`'s `fills` list one frame up and rewrite past fills to the winning side |
| F | important | Hypothesis ids with leading zeros (`H04`, `H004`) are separate families |
| G | important | Spawned passes have random hash seeds: a strategy that iterates a `set` gets a false "broken placebo" and a pass that can't be reproduced |
| H | important | Nine mutations of the new code survive: `passes()`, the finish-line merge, the plain-`str` checks, the holdout reuse flag, the paths row |
| I | minor | Leftovers (see below) |

### A. The p-value is anti-conservative for favourite bets (critical)

**Evidence**
- `one_sided_p` (`harness.py:144-164`) is a cluster-robust t on week totals with G − 1 df. For fair coins it is close to nominal. For a payoff with a long left tail (buying a favourite: +$0.053 most of the time, −$1 rarely), a sample with few losses gives a large t, and a test for mean > 0 rejects too often.
- Null simulation: zero cost, the win probability equal to the price (no edge), each bet $1, `target` dates spread across ISO weeks, run on `one_sided_p` directly. Rejection rate:

  | price | weeks × bets/week | seeds | p ≤ 0.05 | p ≤ 0.01 | p ≤ 0.005 |
  |---|---|---|---|---|---|
  | 0.5 | 12 × 10 | 20,000 | 0.050 | 0.012 | 0.006 |
  | 0.95 | 12 × 10 | 20,000 | **0.123** | **0.052** | **0.014** |
  | 0.95 | 26 × 10 | 20,000 | **0.084** | **0.035** | **0.018** |
  | 0.9 | 12 × 10 | 1,000 | 0.079 | | |
  | 0.95 | 8 × 10, uneven weeks (1-20 bets) | 1,000 | 0.079 | | |
  | 0.1 | 12 × 50 | 1,000 | 0.035 (conservative) | | |

- With 10 trials in a family the bar is p ≤ 0.005, where the false-pass rate is 2.8-3.5 times nominal. At p ≤ 0.01 it's 3.5-5 times. More weeks don't fix it: at p ≤ 0.005, 26 weeks is worse than 12.
- H4 is about the favourite-longshot bias, so "buy the favourite in cell X" is exactly the strategy it will run, often in thin cells.
- **Why the suite misses it**: `test_null_rejection_rate_is_near_nominal` only uses fair coins at p = 0.5 and only checks α = 0.05.

**Fix (Agent 2 picks the method)**
- Use a p-value that holds for skewed binary payoffs. One option that is exact for independent bets: take the larger of the cluster-t p and a null p simulated with each bet winning with probability equal to its cost per share. The larger of two p-values can only be more conservative. Any other method is fine if it passes the test.
- **Required test** (one function): a no-edge null at prices 0.05, 0.5 and 0.95, 12 weeks × 10 bets, at α = 0.05 and α = 0.005. The rejection rate must be at most 1.5 × α + 2 binomial SEs for the seed count used. It must stay offline and run in under about 10s.

### B. `max_quote_age` is free for each run (critical)

**Evidence**
- `run(..., max_quote_age=...)` (`harness.py:271`) accepts any non-negative `timedelta`. It is recorded in the trial and printed in the report, but nothing ties it to the family.
- Probe on `make_world(edge_sd=0)`, the `late` signal strategy, same family:
  - at the default: 0 bets, 790 stale
  - at 2 days: 790 bets, p = 1.5e-12, **passes the bar after 2 trials**, `placebo_problem` None
- The only hint is the row "0 not filled (latest quote older than 2880 min)".
- 08 tells the user to change this value once real data shows the gaps. Real price history has gaps of hours (review 01 F3), so a run with many stale orders invites widening it, and a search loop that sweeps it finds the leak.
- This is the same class as 07's free `alpha`, which was rated critical.

**Fix**
- Pin `max_quote_age` per family the way `split_sha` is pinned: the registry refuses, inside its lock, a trial whose family has an earlier trial with a different `max_quote_age`.
- Do the same for `costs`. Costs can only make a result look worse, but it keeps the family's trials comparable.
- When either value differs from the module default, add a report row that says so.
- Tests: `test_quote_age_is_fixed_per_family`, `test_costs_are_fixed_per_family`.

### C. A strategy holding the caller's `Dataset` carries the holdout into the child (important)

**Evidence**
- `pickled(strategy)` (`passes.py:94-101`) pickles the whole instance. A strategy built as `Calibrated(history=data)`, a likely H4 pattern ("compare with similar past markets"), carries every row, holdout included, into both passes.
- Probe: `CarriesData(w)` on a train run found **2026-07-29** as the latest date in its own data, while the holdout starts 07-20.
- The same happens with `isolate=False` through `deepcopy`.
- 08's claim "the child gets only the visible data, never the caller's Dataset" holds for what the harness sends, not for what the strategy brings with it.

**Fix**
- Pickle with a `pickle.Pickler` subclass whose `reducer_override` raises `TypeError` for any `Dataset` (and `Outcome`). In `isolate=False` mode, do the same dry-run pickle before the start line, so both modes refuse.
- Test: `test_strategy_holding_a_dataset_is_refused`. It must be refused before the start line, so 0 trials are logged.

### D. `__getstate__` runs in the parent with the full `data` on the stack (important)

**Evidence**
- `pickled()` runs at `harness.py:299`, inside `run`, whose frame holds the caller's full `data`.
- Probe: a `__getstate__` that walks the stack to `data`, keeps every outcome and bets on it in the child:
  - 800 bets, p = 1.1e-10, passes the bar
  - the placebo is marked "not informative" (it reads no signals), so nothing looks wrong
- It needs deliberate stack walking, the same class as 07's #12 (important). It does disprove 08's "closes 07's stack-walk route".

**Fix**
- Don't let `run` hold rows the strategy may not see while strategy code runs:
  - compute `visible` first
  - drop the `data` reference (`del data`)
  - only then pickle
- The caller's own frame still holds `data`. So, in the docs: the protection against reading holdout rows from inside the process is loading through `sealed.visible()`, not the process boundary. Correct the wording in `passes.py` and `research-harness.md`.
- Test: `test_getstate_cannot_reach_the_full_dataset`, using a strategy whose `__getstate__` looks only at frames whose code is `harness.run` and records the latest date of any `Dataset` there. It must see no holdout date. Checking only `run`'s frames means the test checks `run`, not the test's own caller frame.

### E. Past fills can be rewritten from inside the pass (important)

**Evidence**
- `decide` (`passes.py:74-91`) keeps `fills` as a local list in the same process (and frame stack) as the strategy.
- Probe: `inspect.currentframe().f_back.f_locals["fills"]` at each decision. Each earlier fill whose market has since resolved (`view.outcome` allows it) is replaced with `dataclasses.replace(f, side=winner)`.
  - Result: 800 bets, 792 won, p = 3e-12, passes the bar, placebo "not informative".
- This is 07's #3 again, now through the stack instead of the order object. It needs frame introspection, so it's important, not critical.

**Fix**
- Make a decision's fills final before the next decision runs.
- In isolated mode, the child sends each decision's fills (and stale count and reads) to the parent over the pipe as soon as they are made. The parent builds the `Pass`, so nothing the child does later can change them.
- In-process mode can't be protected this way. The report already says `isolated: false`; add "fills can be altered by the strategy" to that row.
- Test: `test_past_fills_cannot_be_rewritten`, isolated, with the strategy above. Every settled bet must keep the side it was ordered with.

### F. `H04` is its own family (important)

**Evidence**
- `HYPOTHESIS_ID = r"H[0-9]+(\.[a-z0-9_-]+)*"` (`trials.py:38`). `family_of("H04")` gives `"H04"`, and `family_of("H004.a")` gives `"H004"`, so each starts a fresh count. This is the 07 #7 class.

**Fix**
- Use `H(0|[1-9][0-9]*)(\.[a-z0-9_-]+)*`. `H0` must stay valid, because the tests use `H0.synthetic`.
- Add `"H04"` and `"H004.a"` to `test_bad_hypothesis_ids_are_refused`. Not a new test function.

### G. Random hash seeds in spawned passes (important)

**Evidence**
- Every spawned interpreter gets its own random `PYTHONHASHSEED`, so the iteration order of a `set` of strings differs between the real pass and the placebo, and between runs.
- Probe: `SetOrder` reads no signals and bets on the first 3 ids of a set per decision.
  - isolated, twice: `placebo_problem` = "broken: the strategy read no signals, yet the placebo's bets differ", so `passes_bar` is false, and the bets differ between the two runs
  - `isolate=False`: no flag
- Setting `os.environ["PYTHONHASHSEED"] = "0"` in the parent before the passes made both isolated runs identical and unflagged (checked).
- The effect is a false alarm that blocks an honest pass, and isolated trials that can't be reproduced.

**Fix**
- Set a fixed `PYTHONHASHSEED` in the environment the children inherit, only around `proc.start()`, and restore it after. Record it in the trial (`hash_seed`).
- Test: `test_isolated_passes_use_a_fixed_hash_seed`, with `SetOrder` (put it in `research_strategies.py`). Two isolated runs must give identical bets and no `placebo_problem`.

### H. Mutations of the new code survive (important)

See the mutation table. The behaviour under X7 and X16 is correct today (probed below). What's missing is the tests:

- **X2**: the `real.reads == 0 and fills differ` placebo flag. 08 claims it, but no test has it. After G is fixed, use an in-process strategy that reads no signals and keeps closure state, so the placebo's bets differ. Test: `test_placebo_that_differs_without_signals_is_flagged`.
- **X3**: `registry.passes()` ignoring `placebo_problem`. Test: `test_registry_passes_respects_a_flagged_placebo`. Run the in-process closure strategy from `test_placebo_with_no_bets_is_flagged`; `passes(trial_id)` must be false.
- **X7**: a finish line attached to the wrong trial when two workers' start lines interleave. Probe: start a, start b, finish a gives a = done and b = started (correct). Test: `test_interleaved_start_and_finish_lines_merge_by_id`.
- **X5**: a trial finished twice. Test: `test_a_trial_finishes_once`.
- **X11 and X22**: the plain-`str` checks on `side` and `market_id`. A `str` subclass with a stateful `__eq__` is how 07 #3 would come back. Test: `test_str_subclasses_are_refused` (both fields).
- **X16**: the reuse flag checked against the last access only. Probe: allowed, refused, allowed gives a flag on the third (correct). Test: `test_reuse_is_flagged_after_a_refused_access`.
- **X23**: the "not the repo's paths" row ignores the split path. Test: `test_report_flags_a_non_default_split`, with the default registry path monkeypatched to `tmp_path` so nothing is written to the repo. Or check `Report.default_paths` on a hand-built `Report`.

### I. Minor

- An exception the parent can't unpickle (`__init__` with two required arguments) arrives as `raised: TypeError` without the child's traceback. The count still holds. Catch the error around `conn.recv()` and say which pass raised.
- A child that dies without a result gets the "define it in a .py module" message even when it imported fine (exit code 0 after `os._exit`). Give that text only when the exit happens before the strategy was unpickled, or word it as "possible causes".
- X6: when one pass raises, the other isn't stopped (tests don't notice). Only wasted time.
- A hung child has no timeout. Ctrl-C works and the trial counts.
- `_is_p` returns False for `numpy.float32` p-values, so BH never passes them. It fails closed, but a caller with float32 cells gets silent non-passes. Accept `numbers.Real` and convert to float.
- `registry.passes()` trusts any `append`ed headline. It's fine that `append` stays the API for non-harness tests, but `passes()` could report `record` so a reader can tell a harness run from an appended one.
- Interleaved holdout weeks with `embargo_days=0` are accepted silently (see #13 below). A warning from `SplitSpec`, or a report row, would make it visible.

## Open from 07

- **#13 (embargo): closed in code, open as a decision.** `embargo_days` is symmetric around every holdout date (`holdout.py:69-71`), stored in `split.json`, included in `split_sha`, and pinned by `fix_split`. Mutations R12e and X8 are caught.
  - The user still chooses tail-only or interleaved before the first real `fix_split`.
  - With interleaved weeks, `embargo_days` has to be at least the longest decision lead (7 days for H4's 7d offset). Weather regimes argue for a little more.
- **#16 (what a trial line reproduces): closed enough, except the hash seed (G).**
  - `alpha`, `placebo_seed`, `split_sha`, `split_path`, `max_quote_age`, `isolated`, `log_path` and `source_sha` are all recorded.
  - `source_sha` covers only the strategy's function or class. Helpers, the rest of its module and instance state beyond `params` aren't hashed, and a strategy outside the repo isn't covered by `git_commit`. That's acceptable if the docs say so.

## Mutations

Same runner as 07/08: a fresh copy per mutation, the pattern asserted to occur exactly once and the file asserted changed, then `tests/research` (101 tests) with `-c <copy>/pyproject.toml --rootdir <copy>`.

- I re-ran a subset of 08's table (13 rows plus M0 and MX). Every row matched 08's result. My R6 is a single edit (no minimum weeks), where 08's R6 had two, which is why it fails 1 test, not 2.
- Then 21 new mutations on the new code. Nine are real survivors (H), X4 is equivalent and X14 can't be reached from `run`. Agent 2's re-check didn't cover any of these.

| id | mutation | result | caught by |
|---|---|---|---|
| M0 | none | 101 passed | |
| MX | `raise ImportError` at the top of the copied `strategy.py` | 5 collection errors | proves the copy is imported |
| R1c | raised trials don't count | 2 failed | `test_raising_run_is_counted`, `test_interrupted_run_is_counted` |
| R2 | fill at any quote age | 2 failed | `test_stale_quotes_are_not_filled`, `test_quote_age_boundary` |
| R3a | accept any object with `.side` | 1 failed | `test_only_order_instances_are_accepted` |
| R4a | `isolate=False` by default | 4 failed | the three isolation tests, `test_trial_records_what_it_needs` |
| R6 | no minimum weeks | 1 failed | `test_too_few_weeks_gives_no_p` |
| R7c | `match` instead of `fullmatch` | 1 failed | `test_bad_hypothesis_ids_are_refused` |
| R8 | `passes()` counts only trials up to this one | 1 failed | `test_family_bar_uses_the_current_count` |
| R10b | fills at $1 or more accepted | 1 failed | `test_fill_costing_a_dollar_or_more_is_refused` |
| R12c | split change not refused | 1 failed | `test_split_change_is_refused_by_run` |
| R12e | embargo ignored | 2 failed | `test_embargo_days_are_neither_train_nor_validation`, `test_visible_drops_holdout_rows` |
| N12 | No side priced at the Yes mid | 1 failed | `test_no_fill_is_priced_at_one_minus_the_yes_mid` |
| N17b | normal tail instead of t | 2 failed | `test_one_sided_p_hand_value`, `test_null_rejection_rate_is_near_nominal` |
| N27 | BH `<=` → `<` | 1 failed | `test_bh_passes_at_equality` |
| X1 | no "placebo made no bets" flag | 1 failed | `test_placebo_with_no_bets_is_flagged` |
| X2 | no "read no signals, fills differ" flag | **survives** | |
| X3 | `passes()` ignores `placebo_problem` | **survives** | |
| X4 | `passes()` ignores status | survives, **equivalent**: non-done trials never carry a headline (`_start` sets none, a raised `_finish` passes `None`, `append` is always done) | |
| X5 | a trial can finish twice | **survives** | |
| X6 | the other pass isn't stopped when one fails | **survives** (minor: time only) | |
| X7 | a finish line goes to the latest trial, not its own id | **survives** | |
| X8 | embargo only after holdout dates | 2 failed | embargo tests |
| X9 | `visible()` keeps embargo dates | 1 failed | `test_visible_drops_holdout_rows` |
| X11 | `side` may be a `str` subclass | **survives** | |
| X12 | stale at `>=` instead of `>` | 1 failed | `test_quote_age_boundary` |
| X13 | quotes at 0 or 1 accepted | 1 failed | `test_quotes_outside_0_1_are_refused` |
| X14 | `_OpenMarkets` never resets for an earlier t | survives, **not reachable from `run`** (decision times are sorted); only a strategy reusing an old `View` could hit it | |
| X16 | reuse flag checks the last access only | **survives** | |
| X20 | `never_open` uses `<` | 1 failed | `test_markets_resolved_before_their_decision_are_counted` |
| X21 | no finish line for a raised run | 4 failed | the fix 1 tests and two more |
| X22 | `market_id` may be a `str` subclass | **survives** | |
| X23 | the paths row ignores the split path | **survives** | |
| X24 | `passes()` bar fixed at ALPHA | 1 failed | `test_family_bar_uses_the_current_count` |

## Claims in 08, spot-checked

| # | claim | holds? | evidence |
|---|---|---|---|
| 1 | 413 passed, `tests/research` 101 | yes | suite run above |
| 2 | "the strategy is pickled before the start line; a closure never starts" | yes | `harness.py:299` before `:303`. But pickling runs strategy code in the parent (D) |
| 3 | "the child gets only the visible data, never the caller's Dataset, which also closes 07's stack-walk route" | **partly** | true for what the harness sends (child stack walk: 06-19 only). False for a strategy carrying data (C), and `__getstate__` in the parent (D) |
| 4 | "readers take the lock too" | yes | `trials()`, `verify()`, `head()`, `_finish`, `access_log()` all use `locked()` |
| 5 | "a flagged placebo makes `passes_bar` false, and `registry.passes` agrees" | code yes, **untested** | `harness.py:207`, `trials.py:230`; X3 survives |
| 6 | "null check: fair coins, 8 weeks, 1,000 seeds: 0.058" | yes for fair coins | my runs 0.050-0.057. Not true for skewed payoffs (A) |
| 7 | "the registry refuses, inside its lock, a different `split_sha`" | yes | `trials.py:155-158`; R12c caught |
| 8 | "BH: NaN never passes, ranked last, stays in m" | yes | `trials.py:322-332`; float32 is a minor edge (I) |

## Still unknowable without real data

- How stale real quotes are at decision times, which is what B's value should be.
- How skewed the real cells are (price levels, bets per week), which says how much A matters in practice. The fix should not depend on it.
- Whether the Windows code paths work. Spawn under the `uv run` launcher and the `msvcrt.locking` branch have never been run. Run `uv run pytest` on the PC, especially `tests/research/test_isolation.py` and the lock tests in `test_trials.py`.
- Everything in 07's "Unknowable without real data" list still applies.

## Decisions for the user

1. **The holdout shape** (open since 07): tail only, or interleaved weeks with `embargo_days` of at least 7 for H4.
2. **`max_quote_age`**: once B is fixed it's pinned per family at the first trial, so pick the value before the first real H4 run.

## Appendix: the mutation runner

`python runner.py <copy-base> <repo> [ids,comma,separated]`, with `mutations.py` next to it holding `M`, a list of `(id, "research/<file>.py" or None, old, new)`. Run it from a scratchpad, never inside the repo.

```python
import re, shutil, subprocess, sys; from pathlib import Path
from mutations import M
BASE, REPO, WORK = Path(sys.argv[1]), sys.argv[2], Path(__file__).parent / "work"
ids = set(sys.argv[3].split(",")) if len(sys.argv) > 3 else None
for mid, f, old, new in M:
    if ids and mid not in ids: continue
    d = WORK / re.sub(r"\W+", "_", mid); shutil.rmtree(d, ignore_errors=True)
    shutil.copytree(BASE, d, ignore=shutil.ignore_patterns("__pycache__"))
    if f:
        p = d / "src/pmscan" / f; txt = p.read_text()
        assert txt.count(old) == 1, f"{mid}: pattern count {txt.count(old)}"
        p.write_text(txt.replace(old, new)); assert p.read_text() != txt
    (d / ".bt").mkdir()
    out = subprocess.run(["uv", "run", "--project", REPO, "pytest", "tests/research", "-q", "-p", "no:cacheprovider",
                          "-c", str(d / "pyproject.toml"), "--rootdir", str(d), "--basetemp", str(d / ".bt"),
                          "--tb=no", "-rfE"], cwd=d, capture_output=True, text=True)
    lines = out.stdout.strip().splitlines()
    failed = [l.split("::")[-1].split(" ")[0] for l in lines if l.startswith(("FAILED", "ERROR"))]
    print(mid, "|", lines[-1] if lines else out.stderr[-300:], "|", ", ".join(failed[:6]), flush=True)
```

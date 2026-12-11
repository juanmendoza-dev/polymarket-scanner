# 10: fixes for review 09 (research harness)

Agent 2, on the Mac, 2026-12-10. Built from the Agent 2 prompt for 09 and `09-review-findings.md`. Start: `8ab3d82`. Work was done in the `fix09` worktree (branch `fix09-work`), one commit per fix, each pushed. Landing on `main` with `gwt land` (`--no-ff`) comes after this file is committed.

**Count: 413 → 427 passed** under `uv run pytest` (14 new test functions, one per name in the prompt, no `parametrize`). `tests/research` alone: 101 → 115. Nothing skipped or xfailed, and no test deleted.

Blind: nothing under `data/` was opened, no `pmscan` command was run, and no real data was used. Every run in this file is on `make_world`, a hand-built `Dataset` or hand-built bets. Scratch work (prototypes, the mutation runner, probes) lived in this session's scratchpad, with temp paths there. Tests write only under `tmp_path`.

## What changed, by finding

### A. p-value for skewed payoffs (critical)

- **Method:** `run` now judges by `p_value(bets)`, the larger of two p-values:
  - `one_sided_p`: the cluster t on ISO-week totals, unchanged.
  - `simulated_p` (new): no-edge samples in which each bet wins with probability equal to its cost per share, independently, so the expected profit is exactly 0. The p-value is the share of samples whose week-total t (the same statistic) is at least the observed one.
  - Samples are drawn with Besag and Clifford's sequential rule: stop once `SIM_HITS = 50` samples reach the observed t (p = 50 / drawn), else at `SIM_DRAWS = 20,000` (p = (hits + 1) / 20,000). The p-value stays valid and costs little when p is large. Seeded (`SIM_SEED = 0`). Ties and NaN samples count against the strategy. NaN when the t is NaN.
- **Why the same t, not total profit:** I tried both. With total profit as the simulated statistic, the larger of the two p-values was conservative at fair prices: 0.025 at α = 0.05 for 50c bets. Simulating the same t gave 0.048. Both hold at 95c.
- **Null check**, 12 weeks × 10 bets, 2,000 seeds, zero cost (the test's setup):

  | price | t alone, α = 0.05 | t alone, α = 0.005 | now, α = 0.05 | now, α = 0.005 | limit (1.5α + 2 SE), 0.05 / 0.005 |
  |---|---|---|---|---|---|
  | 0.05 | 0.025 | 0.001 | 0.025 | 0.001 | 0.0847 / 0.0107 |
  | 0.5 | 0.0555 | 0.0025 | 0.048 | 0.0025 | same |
  | 0.95 | **0.1165** | **0.0125** | 0.0125 | 0.0 | same |

  At 95c and 5c the rates sit below nominal because the payoffs are lumpy (at 95c the result is mostly the number of losses, so exact levels can't be hit).
- **Floor:** p can't go below 1 / 20,000 = 0.00005. A Bonferroni family past 1,000 trials can't pass. That is documented, and `SIM_DRAWS` can be raised.
- **Recorded:** the headline carries `p_week_t` and `p_simulated` next to `p_value`. The trial records `p_simulation` (draws, hits, seed). The report row shows all three.
- `MIN_WEEKS` is unchanged. `test_one_sided_p_hand_value` and `test_null_rejection_rate_is_near_nominal` are **not rewritten**: `one_sided_p` is still the plain t, and those tests pin it.
- Commit `d73881d`. Test: `test_null_holds_for_skewed_prices` (3.7s). It also does one in-process `run` on a no-edge 95c world (`favourites(seed=1)`), where the simulated p is the larger one. It asserts `r.p_value == p_value(r.bets) == max(t, sim) > one_sided_p(r.bets)`, so a `run` that went back to the t alone fails it too (RA2 below).

### B. `max_quote_age` and `costs` pinned per family (critical)

- `TrialRegistry._new_trial` now checks, inside the lock, `PINNED = ("split_sha", "max_quote_age", "costs")` against every earlier trial of the family. This generalises the old split check, with the same rule: an earlier trial without the field isn't compared.
- `append` writes `costs` but no `max_quote_age` or `split_sha`. So:
  - hand-appended trials are held to the family's costs;
  - a hand-appended trial can't join a family the harness has run, which was already true for the split.
- `Report` has a `costs` field. When either value isn't the module default, a row says so: `| settings fixed for this family | max_quote_age 2,880 min (default 90) |`, or `costs 3c added, fee rate 0.01 (default 2c, 0.01)`.
- Commit `0526d28`. Tests: `test_quote_age_is_fixed_per_family`, `test_costs_are_fixed_per_family`.

### C. A strategy holding a `Dataset` is refused (important)

- `passes._Guard` is a `pickle.Pickler` whose `reducer_override` raises `HeldDataError` (a `TypeError`) for any `Dataset` or `Outcome` instance. `pickled()` uses it.
- `isolate=False` runs a dry run (`check_holds_no_data`) that also looks into what closures captured. It raises only on a Dataset or Outcome and ignores every other pickling failure, so the in-process closures in the tests still run.
- Both happen before the start line.
- Limits (documented):
  - a module global isn't seen; a strategy module that loads data at import brings it into the child;
  - plain values copied out of the data aren't seen;
  - the dry run stops at the first other unpicklable object.
- Commit `f42a2f7`. Test: `test_strategy_holding_a_dataset_is_refused`. Both modes, a `Dataset` and a dict of `Outcome`s, plus an in-process closure that captured the data; 0 trials logged. A strategy holding plain values still runs.

### D. No full `data` in `run`'s frame while strategy code runs (important)

- `run` builds `visible` and `bettable`, then `del data`, and only then touches the strategy: `name` and `params` (which can be properties), the pickling or dry run, and the passes.
- The wording is fixed in `passes.py` and the docs: what keeps holdout rows out of the process is loading through `SealedSplit.visible()`. The caller's frame still holds whatever it loaded.
- Commit `0da47d6`. Test: `test_getstate_cannot_reach_the_full_dataset`. `LooksUpTheStack.__getstate__` looks only at frames whose code is `harness.run.__code__` and records the latest date of every `Dataset` there; it runs in both modes. It must find something (the train data), and nothing on or after 07-20. Checked by hand: with `del data` replaced by `pass`, it fails.

### E. Fills are final when made (important)

- `passes.decisions()` is a generator: per decision it yields `(fills, stale, reads)` and keeps nothing across decisions.
- The child sends `("step", fills, stale, reads)` after each decision (pickled when sent), then `("done",)`. The parent builds each `Pass`.
- The parent reads both pipes with `multiprocessing.connection.wait`, not one after the other. A pass that sends every decision would otherwise block on a full pipe while the parent reads the other pass, which would serialise the two passes. It also means a failing pass stops the other one at once (09's X6 and I).
- `decide()` (in-process) collects from the same generator; the strategy can still reach that list. The report row now reads "isolated: false (both passes ran in this process; module or class state can carry over, and the strategy can alter fills)".
- Commit `1c587d0`. Test: `test_past_fills_cannot_be_rewritten`. `FillRewriter` walks every frame up the stack and rewrites every list of `Fill`s it finds, not just a local called `fills`, so renaming can't hide the list. Isolated: 800 bets, all `"no"`. The same strategy in process does flip sides, which shows the rewriter works and matches the report row.

### F. No leading zeros in hypothesis ids (important)

- `HYPOTHESIS_ID = H(0|[1-9][0-9]*)(\.[a-z0-9_-]+)*`. `H0.synthetic` is still valid.
- Commit `5d27a4f`. `"H04"` and `"H004.a"` added to `test_bad_hypothesis_ids_are_refused` (not a new test).

### G. Fixed hash seed for spawned passes (important)

- `passes._fixed_hash_seed()` sets `PYTHONHASHSEED=0` (`HASH_SEED`) only around the loop that starts the processes, and restores the old value (or removes it) after. The trial records `hash_seed`: 0 when isolated, None in process.
- `SetOrder` added to `research_strategies.py`.
- Commit `b161f06`. Test: `test_isolated_passes_use_a_fixed_hash_seed`. Two isolated runs: identical bets, no `placebo_problem`, `hash_seed == 0` in both trials, and the parent's environment is unchanged afterwards.

### H. Tests for 09's surviving mutations (important)

Commit `a06d2d9`.

| 09 id | test |
|---|---|
| X2 | `test_placebo_that_differs_without_signals_is_flagged`: an in-process closure that bets Yes in the first pass and No in the second (it counts passes by time going backwards). Both passes bet, so X1's flag can't be what fires |
| X3 | `test_registry_passes_respects_a_flagged_placebo`: the closure from `test_placebo_with_no_bets_is_flagged`; asserts `p <= bar` and a flagged placebo, then `passes(trial_id)` is False |
| X7 | `test_interleaved_start_and_finish_lines_merge_by_id`: start a, start b, finish a gives a done and b started; then b's finish |
| X5 | `test_a_trial_finishes_once`: a second finish raises "already finished"; finishing an appended trial raises "wasn't started"; the log has 3 lines |
| X11, X22 | `test_str_subclasses_are_refused`: `side` and `market_id` as a `str` subclass (`Sneaky`), each an `OrderError` |
| X16 | `test_reuse_is_flagged_after_a_refused_access`: allowed, refused, allowed gives the flag on the third |
| X23 | `test_report_flags_a_non_default_split`: `dataclasses.replace` on a tmp run's `Report` with the repo's log path and another split (row present), the other way round (present) and both default (absent). Nothing is written to `data/` |

### I. Minor (commit `e108b2b`)

- **A child's exception the parent can't rebuild:** the child now sends the exception as bytes, with its summary and traceback. The parent rebuilds it, or raises `ChildProcessError("the real pass raised TwoArgError: 1/2, which can't be rebuilt in this process (rebuilding it raised TypeError: ...)")` with the child's traceback as a note. Probed with a two-argument `__init__`. The trial counts as `raised: ChildProcessError`.
- **"Define it in a .py module"** is now only given as a possible cause. The child sends `("loaded",)` after unpickling the strategy, so a death after that says "It had loaded the strategy, so it was killed, crashed or called os._exit while running it". Probed with `os._exit(0)`.
- **The other pass is stopped when one fails**: that came with E (the `wait` loop, then `terminate` in `finally`).
- **`_is_p` accepts `numbers.Real`** (numpy float32/float64) and still refuses `bool`; BH compares `float(p)`. Probed: `[float32(.001), float64(.02), np.True_, .3]` gives `[True, True, False, False]`.
- **`fix_split` warns `EmbargoWarning`** when holdout weeks are interleaved and `embargo_days` is 0. The warning is raised in `fix_split`, not `SplitSpec`, which `SealedSplit` rebuilds on every load. The existing tests that fix such a split now expect it (`pytest.warns`), so the suite prints no warnings. These five call sites are the only edits to existing tests, apart from the bad-id list (F).

### Docs

`docs/research-harness.md` (`8fdeb32`) covers:
- the new p-value and its floor
- pinned quote age and costs
- refused data-holding strategies and the dry run's limits
- `del data` and the corrected "what keeps holdout rows out" wording
- fills sent per decision, and what in-process mode allows
- the hash seed
- ids without leading zeros
- the embargo warning
- error messages from a failing pass
- the source hash's coverage (09's #16)
- what the main process still trusts from a child

## Mutation re-check

Runner: 09's appendix, run from the scratchpad on a fresh copy of `src`, `tests` and `pyproject.toml` taken at `8fdeb32` (the last code and docs commit), with one extension from 08: a mutation may list several edits. It asserts each pattern occurs exactly once and the file changed, then runs `tests/research` (115 tests) with `-c <copy>/pyproject.toml --rootdir <copy> -p no:cacheprovider` and a pre-created `--basetemp`, in three parallel slices.

MX proves the copy is imported. RC, RE, RG, X11 and X22 change code that runs in the spawned child, or code that decides what reaches it, and they turn red, so the children use the copy too.

**Result: each revert of fixes 1-7 turns its own test red, and only that test; all eight of 09's survivors that got tests are now caught.** X6 still survives, as expected (see below). 21 runs, 36-40s each.

| id | mutation | result | caught by |
|---|---|---|---|
| M0 | none (control) | 115 passed | |
| MX | `raise ImportError` at the top of the copied `strategy.py` | 5 collection errors | proves the copy is imported |
| RA | `_larger` returns the t's p (fix A reverted) | 1 failed | `test_null_holds_for_skewed_prices` |
| RA2 | `run` judges by the t's p again, the function untouched | 1 failed | `test_null_holds_for_skewed_prices` (the call-site check) |
| RB1 | `max_quote_age` not pinned | 1 failed | `test_quote_age_is_fixed_per_family` |
| RB2 | `costs` not pinned | 1 failed | `test_costs_are_fixed_per_family` |
| RC | the pickler lets a `Dataset` or `Outcome` through | 1 failed | `test_strategy_holding_a_dataset_is_refused` |
| RD | `del data` replaced by `pass` | 1 failed | `test_getstate_cannot_reach_the_full_dataset` |
| RE | the child runs the whole pass, then sends every fill at the end | 1 failed | `test_past_fills_cannot_be_rewritten` |
| RF | the old id pattern `H[0-9]+...` | 1 failed | `test_bad_hypothesis_ids_are_refused` |
| RG | `PYTHONHASHSEED` not set | 1 failed | `test_isolated_passes_use_a_fixed_hash_seed` |
| X2 | no "read no signals, fills differ" flag | 1 failed | `test_placebo_that_differs_without_signals_is_flagged` |
| X3 | `passes()` ignores `placebo_problem` | 1 failed | `test_registry_passes_respects_a_flagged_placebo` |
| X5 | a trial can finish twice | 1 failed | `test_a_trial_finishes_once` |
| X6 | the other pass isn't stopped when one fails | survives | no test (minor, time only; the prompt asked for the behaviour, which is in) |
| X7 | a finish line goes to the latest trial, not its own id | 1 failed | `test_interleaved_start_and_finish_lines_merge_by_id` |
| X11 | `side` may be a `str` subclass | 1 failed | `test_str_subclasses_are_refused` |
| X16 | the reuse flag looks at the last access only | 1 failed | `test_reuse_is_flagged_after_a_refused_access` |
| X22 | `market_id` may be a `str` subclass | 1 failed | `test_str_subclasses_are_refused` |
| X23 | the paths row ignores the split path | 1 failed | `test_report_flags_a_non_default_split` |

Not re-run this round:
- X4 (equivalent) and X14 (not reachable from `run`).
- The 08 rows that 09 re-checked. Their tests are unchanged and still pass (M0), but that doesn't show each of those mutations would still be caught.

## Test counts and timings

On the Mac. The machine was under heavy load for part of the session (load average about 8), so single timings vary by tens of seconds; the "before" run below was taken under that load.

| | before (`8ab3d82`) | after |
|---|---|---|
| `uv run pytest` | 413 passed in 73.3s | 427 passed in 56.7s |
| `tests/research` | 101 passed in 27.4s | 115 passed in 36.0s |

08 measured the "before" suite at 44.4s and 24.7s on a quiet machine. The slowest new test is `test_null_holds_for_skewed_prices` at 3.7s (6,000 p-values). Strong-edge runs now pay the full 20,000 simulated samples. Measured on the Mac (load average about 6), 5 calls each:
- `SignalEdge` on the test's edge world: 1,466 bets, simulated p = 0.00005 (the floor), 0.20s per `simulated_p`.
- `buy_every_yes` with no edge: 8,000 bets, p = 0.98, 0.008s; it stops after a few hundred samples.

## Skipped, and why

- **A hung child has no timeout** (09, I). It wasn't in the prompt's list; Ctrl-C works and the trial counts.
- **`registry.passes()` reporting `record`** (09, I). Not in the prompt's list.
- **X6 has no test.** The prompt asked for the behaviour (stop the other pass), not a test; the behaviour is in, see the table.
- **The main process trusts what a child sends.** A strategy in a child can patch `View` or `fill`, or write made-up messages to the pipe, and the parent accepts the fills. That is the same class as reading `view._data` (deliberate cheating), and it's documented. Re-filling in the parent from its own data (same quote and same cost for the market, side and `t` each fill names, with `t` checked against the pass's decision times) would close it. **Left for Agent 1 to judge.**
- **`size` may be a `float` subclass**, so `float(size)` and `size > 0` can run strategy code inside `fill`. Only fills of the current decision exist then, and their outcomes aren't known yet. Not in the list.
- **`ROADMAP.md`** isn't updated, because the prompt forbids it, although `AGENTS.md` asks for it. Agent 0 should add this session's row: fixes for 09 done, 427 tests, Windows run pending.

## Needs the user

1. **The holdout shape**, before the first real `fix_split`: tail only, or interleaved weeks with `embargo_days` of at least 7 for H4. `fix_split` now warns on interleaved weeks with no embargo.
2. **`max_quote_age` (and `costs`)**: each family keeps the values of its first trial, so pick them before the first real H4 run. 90 minutes is still a placeholder.
3. **A Windows run**: `uv run pytest` on the PC, especially `tests/research/test_isolation.py` and the lock tests in `test_trials.py`. Still never run there:
   - spawn under the `uv run` launcher
   - the `msvcrt.locking` branch
   - `connection.wait` on Windows pipes
   - `PYTHONHASHSEED` reaching a spawned child through `os.environ`

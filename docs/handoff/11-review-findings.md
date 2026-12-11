# Review 11: re-check of the review 09 fixes (research harness)

**Verdict: Fix first.** 10's fixes hold against every exploit I wrote for 09, and the fixed-quote-age and skewed-price cases are now closed. Two new routes still reach a false `passes_bar` through the public API:

- **A2.** The p-value is still too optimistic when favourite bets are also correlated within a week. At α = 0.001 a no-edge null passes 3.7-4 times as often as it should. The simulation assumes independent bets and the t ignores skew, so when both are present the larger of the two covers neither.
- **K.** Negative costs are accepted. `Costs(-0.05, 0.01)` or a negative fee rate lets a no-edge `buy_every_yes` pass the bar. 09 assumed costs "can only make a result look worse", and that doesn't hold below zero.

I also found 6 important findings and 3 minor ones. On macOS, isolation, locks and the hash seed work as 10 describes. Windows is still not run.

Date: 2026-12-11. Reviewer: Agent 1 (Opus), on the Mac. HEAD: `5dc2938`. Fix range: `git diff 8ab3d82..HEAD -- src tests docs/research-harness.md`.

## What I did

- **Read**: `AGENTS.md`, `docs/handoff/agents.md`, 09, 10, the whole diff, and all of `harness.py`, `passes.py` and `trials.py`.
- **Suite**: `uv run pytest` gives **427 passed** (56.3s). `tests/research` gives **115 passed** (33.4s). Both match 10.
- **Blind**: I didn't open `data/` and ran no `pmscan` command. Every probe ran on `make_world`, hand-built bets or hand-built logs, in a copy of `src`, `tests` and `pyproject.toml` in this session's scratchpad. Each probe asserts that `pmscan.__file__` is the copy.
- **Mutations**: 09's runner, extended so one mutation can make several edits. It runs four at a time.

Severity: **critical** = a strategy or a search loop can get an answer it shouldn't, or a number is wrong. **Important** = weakens a guard or a test. **Minor** = hygiene.

## Findings

| # | severity | finding |
|---|---|---|
| A2 | critical | The p-value is anti-conservative for favourite bets that are correlated within a week, at Bonferroni-sized bars |
| K | critical | Negative `added` cost or fee rate is accepted, and a no-edge strategy then passes |
| L | important | The parent trusts what a child sends: forged fill messages, and unpickling that runs strategy code in the parent |
| M | important | The in-process dry run stops at the first unpicklable attribute, so a lambda before the data hides it |
| N | important | `timedelta` and `Costs` subclasses get past the pin: one value is recorded, another is used |
| O | important | `simulated_p` internals aren't pinned by any test: p of 0, ties, the stop count (N2-N5 survive) |
| P | important | `test_past_fills_cannot_be_rewritten` only finds lists in frame locals, so a "send everything at the end" child passes it (RE variant survives) |
| Q | important | Nothing tests that the pins are checked inside the lock (N10b survives), or that a `name` property can't reach `data` (N11 survives) |
| R | minor | The fixed public `SIM_SEED`, `os.environ` changed in a threaded caller, and a family rename that escapes the pins |

### A2. Week-correlated favourites (critical)

**Evidence.** I computed `p_value` and its parts directly. Zero cost, $1 bets, `target` dates spread over ISO weeks. In the clustered null, each week's true win probability is price ± spread, with equal chance of each sign, so the mean equals the price (no edge). The weeks form a weather regime that all of that week's bets share. Seeds 10,000 and up:

| null | weeks × bets | seeds | α = 0.05 | α = 0.01 | α = 0.005 | α = 0.001 |
|---|---|---|---|---|---|---|
| independent 0.95 | 12 × 10 | 2,000 | 0.0125 | 0.0 | 0.0 | |
| independent 0.95 | 26 × 20 | 4,000 | | | 0.0020 | 0.0003 |
| independent 0.50 (control) | 26 × 20 | 4,000 | | | 0.0060 | 0.0018 |
| clustered 0.95 ± 0.04 | 26 × 20 | 6,000 | 0.068 | **0.019** | 0.0070 | **0.0037** |
| clustered 0.95 ± 0.04 | 52 × 20 | 3,000 | 0.052 | 0.015 | 0.0053 | 0.0013 |
| clustered 0.90 ± 0.06 | 26 × 20 | 4,000 | 0.049 | 0.013 | 0.0055 | **0.0020** |
| clustered 0.80 ± 0.10 | 26 × 20 | 4,000 | 0.052 | 0.009 | 0.0057 | **0.0040** |

- At α = 0.001, 0.0037 and 0.0040 are 6-7 SEs above nominal. Both exceed 09's own limit of 1.5α + 2 SE (about 0.0025).
- How the parts split up, for clustered 0.95 ± 0.04 at 26 × 20 and α = 0.001: the t alone gives 0.0097 and the simulation alone 0.0040. The larger of the two equals the simulation. The simulation assumes independence, which is why it fails here.
- α = 0.001 is the Bonferroni bar after 50 trials, and close to BH's first-rank threshold for an H4 study with tens of cells.
- 09's required test covered only independent bets, at α = 0.05 and 0.005. That's why this passed.
- How much it matters depends on how much real weeks swing. That can't be known blind.

**Fix (Agent 2 picks the method).** One of:
- a p that holds on the clustered nulls above, for example a simulation that adds a week-level shared shock sized from the observed spread of the week totals;
- or a guard: when the week totals are more spread out than independent bets would give, the run can't pass, and a report row says why.

Required test: the clustered nulls 0.95 ± 0.04 and 0.80 ± 0.10 at 26 × 20, at α = 0.005 and 0.001, within 1.5α + 2 SE. `test_null_holds_for_skewed_prices` must still pass.

### K. Negative costs (critical)

**Evidence.** `run(buy_every_yes, make_world(edge_sd=0), costs=Costs(-0.05, 0.01))` as the first trial of a fresh family gives 1,600 bets, p = 0.0035, and **passes**. `Costs(0.0, -0.5)` gives p = 0.00005 and **passes**. The only hint is the "settings fixed" row. A negative fee rate even looks plausible, because it reads like a maker rebate, but every fill here is a taker fill. `run` (`harness.py:356-372`) checks `max_quote_age` and leaves `costs` unchecked.

**Fix.** Refuse `added < 0` and `fee_rate < 0` (and non-finite values) at the top of `run`, before the start line. Test: `test_negative_costs_are_refused`.

### L. The parent trusts the child (important)

10 left this for me to judge. My answer: **it isn't acceptable as it stands.** It undercuts what `isolated: true` claims, and the fix is cheap.

**Evidence.** Both strategies are in a module, run isolated on `make_world(edge_sd=0)`, and use frame walking:
- `Backdater` orders nothing. It finds `conn` in `_child`'s frame. At each decision it sends `("step", [Fill(...)])` for every market that has resolved since, on the winning side, at an old quote. Result: 1,560 bets, all won, p = 0.00005, **passes**, no placebo flag.
- `ParentForger` sends one message holding an object whose `__reduce__` runs a module function **in the parent** while `conn.recv()` unpickles it (`passes.py:277`). That function walks up to `_evaluate`'s `visible` and builds a winning fill for every bettable market. Result: 1,600 of 1,600 won, **passes**.
- `_rebuilt` (`passes.py:224`) also calls plain `pickle.loads` on the child's exception bytes, which is a second route into the parent.

Rated important, like 09's D and E, because it takes deliberate frame walking.

**Fix.**
- Child to parent: use `send_bytes`/`recv_bytes`, and unpickle with a restricted `Unpickler` whose `find_class` allows only `Fill`, `datetime`, `timezone`/`timedelta` and plain builtins. For exceptions, rebuild only built-in exception types; otherwise send the summary and traceback text.
- In the parent, check each fill against its own copy of the world:
  - the market is bettable;
  - `t` is one of the pass's decision times, and the market is open at `t`;
  - `mid` and `quote_age_min` match what `fill()` would give for that side at `t`;
  - steps arrive in decision-time order;
  - `size` is finite and above 0.
- A mismatch raises, and the trial counts as raised.
- Test: `test_forged_child_messages_are_refused`, with `Backdater` and `ParentForger`.

### M. The in-process dry run misses data behind a lambda (important)

**Evidence.** `KeyThenHistory(key=lambda m: m.market_id, history=data)` is a sort key plus history, a likely notebook pattern. With `isolate=False` it ran: 1,600 of 1,600 won, **passes**. The cause: `check_holds_no_data` (`passes.py:170-180`) ignores the pickling error from the lambda and stops there, so it never reaches `history`. With the attributes in the other order it is refused. Isolated mode refuses it, because the lambda can't be pickled.

**Fix.** The dry run puts a stand-in in place of **every** `FunctionType`, not only closures (its cells, defaults and kwdefaults), and for any other object that can't be pickled it carries on rather than stops (for example by recursing into `__dict__`/slots). Optionally, `passes_bar` could require `isolated`. The report already says in-process fills can be changed. Test: `test_in_process_dry_run_sees_past_a_lambda`.

### N. Settings that lie (important)

**Evidence.** Both cases are second trials in a family whose first trial used the defaults:
- `Liar(timedelta)` reports `total_seconds() == 5400`, and its `__lt__` always returns False, so `age > max_quote_age` is never true. Run with `days=2` it **passes**: 1,580 bets, 0 stale. The log records 5400.0, and the pin accepts it.
- `ShiftyCosts(Costs)` returns `added` 0.02 on the first read, which is what `_start` records, then -0.05. It **passes**, and the log shows default costs.

It takes deliberate code in the caller, the same class as 09's X11/X22.

**Fix.** At the top of `run`, rebuild plain values: `max_quote_age = timedelta(seconds=float(max_quote_age.total_seconds()))` after `type(max_quote_age) is timedelta`, and `costs = Costs(float(costs.added), float(costs.fee_rate))` after `type(costs) is Costs`. Use only the rebuilt values from then on. Test: `test_settings_must_be_plain_types`.

### O. `simulated_p` isn't pinned (important)

Four mutations of `simulated_p` survive (see the table):
- **N2**: p = hits / 20,000, so p can be 0 and passes any bar.
- **N3**: the stop is off by one.
- **N4**: `SIM_HITS = 5`.
- **N5**: ties and NaN count for the strategy. In that copy, the 0.95 null at 12 × 10 and α = 0.05 goes from 0.0125 to **0.0455**. That's nearly 4 times as many false passes, still under the test's limit.

I checked the real function against exact enumeration (all 2ⁿ outcomes):

| case | exact p | `simulated_p`, seed 0 | mean of seeds 1-199 (sd) |
|---|---|---|---|
| 3 weeks × 2 bets at 0.5, one loss in weeks 2 and 3 | 0.4219 | 0.4032 | 0.4260 (0.045) |
| 3 weeks × 3 bets at 0.9, one loss | 0.7748 | 0.7813 | 0.7829 (0.051) |
| 4 weeks, mixed prices 0.2-0.95 | 0.0580 | 0.0617 | 0.0590 (0.008) |

The code is right today. Nothing stops it from drifting.

**Fix.** Test `test_simulated_p_hand_values`:
- the three enumerated cases above (mean over about 50 seeds within 3 sds of exact);
- a tie case, where every sample's t equals the observed one, so p must be 1;
- a floor case, a strong edge, where p equals 1 / `SIM_DRAWS` exactly and is never 0;
- one case whose B-C stop is checked by hand: p = `SIM_HITS` / samples drawn.

### P. The fill-rewrite test can be passed without the guard (important)

**Evidence.**
- My RE variant: the child collects every step with `steps = list(decisions(...))` and only then sends them. **It survives.** The lists live inside `list()`'s own list, not in any frame local, and `FillRewriter` only walks frame locals.
- A `GcRewriter` that searches `gc.get_objects()` for lists of `Fill` and flips them:
  - on base: 1,600 bets, 815 won, doesn't pass (the guard holds);
  - on the RE copy: 1,580 won, **passes**.
- 10's "renaming can't hide the list" is right for renaming, but not for lists that no frame names.

**Fix.** Make `FillRewriter` (or a second strategy in the same test) use `gc.get_objects()`. No new test function.

### Q. Untested guards (important)

- **N10b**: the pin check reads the log with `checked()` *before* taking the lock. **It survives**, so nothing tests that pins are checked inside the lock. Two workers starting a family's first trials at the same time, with different quote ages, could both get in. Test: `test_pins_are_checked_inside_the_lock`. For example, wrap `_check_pinned` so that it tries a non-blocking lock on the lock file from a second handle and asserts that the attempt fails.
- **N11**: `del data` moved after `name = getattr(strategy, "name", ...)`. **It survives.** 10's claim that `name` and `params` run only after `del data` is true in the code but untested. Test: `test_strategy_attributes_cannot_reach_the_full_dataset`, with a `name` property and a `params` property that look only at `harness.run`'s frames, the same way `LooksUpTheStack` does.

### R. Minor and notes

- **`SIM_SEED = 0` is fixed and public.** The p is deterministic for a given set of bets. A search loop can't change the seed, and every variant it tries is a trial, so picking up Monte Carlo luck (about 1/√50 relative at the stop) costs more than it gains. No fix needed. Recording a per-trial seed would make deliberate fitting to the stream harder.
- **`_fixed_hash_seed` sets `os.environ` for the whole process.** Search workers in threads (not processes) can race on it. Say so in the docs, or take a module lock around starting the processes.
- **Pins are per family.** A rename (`H5`) or a family whose first trial was `append`ed lets the first harness run pick any quote age: probe "H5 at 2 days" passed. That's built into per-family pins. **This is for the user to decide**: fix `max_quote_age` and `costs` once for the whole log (for example in `split.json`), since they describe the venue and the data, not a hypothesis.
- **The 1/20,000 floor** matters only past 1,000 Bonferroni trials in a family, or 1,000 BH cells. Not an issue at H4's sizes.
- **A2's test is calibrated.** At 26 weeks × 20 bets with 2,500 seeds, today's code stays under the limit, so that test would pass without a fix. The null in `agent2-prompt.md` (0.95 ± 0.04, 16 × 20, seeds 0-5999) gives 75 and 26 rejections against limits of 55.9 and 13.9 at α = 0.005 and 0.001. It takes 12s.
- **Cost of the simulation** at the floor, a strong edge on the Mac: 5,000 bets take 0.6s, 20,000 take 2.5s, 50,000 take 7.2s. Fine.
- X6 (the other pass isn't stopped) still survives without a test, as 10 says. Only time is lost.

## Re-probe of 09's findings

| 09 # | probe | result |
|---|---|---|
| A | null rates at 0.05/0.5/0.95, 12 × 10, 2,000 seeds | **closed for independent bets**: 0.0125 / 0.048 / 0.025 at α = 0.05, matching 10. Open for week-correlated bets (A2) |
| B | 2nd trial in a family at 2 days; validation split; other costs; 90 min + 1 µs; after a crashed start line; `append` into a harness family | **all refused**, inside the lock (`trials.py:158-162`). Routes left: rename (R), lying subclasses (N) |
| C | nested dict, `__reduce__`, `Dataset` subclass, tuple of `Outcome`, in both modes | **all refused, 0 trials**. Lock then data: refused (pickle, or `deepcopy` in process). Lambda then data in process: **runs** (M) |
| D | `del data` before strategy code | holds in code (`harness.py:387`); `name` untested (Q) |
| E | rewriting past fills | holds against frame and gc rewriters; new routes through the pipe (L) |
| F | `H04`, `H004.a`, `H4 `, ` H4`, `H٤`, `Ｈ4`, `h4`, `H4\n`, `H4.`, `H4..a`, `H-4`, `H4.é` | **all refused** |
| G | hash seed | the test passes; RG and N15 (seed set to "random") are both caught |

## Mutations

09's runner on fresh copies taken at `5dc2938`. It asserts each pattern occurs exactly once and the file changed, then runs `tests/research` (115) with `-c <copy>/pyproject.toml --rootdir <copy>`. MX proves the copy is imported. RC, RE, RG, X11, X22 and N15 change code that runs in the spawned child, so the children use the copy too.

| id | mutation | result | caught by |
|---|---|---|---|
| M0 | none | 115 passed | |
| MX | `raise ImportError` at the top of the copied `strategy.py` | 5 errors | proves the copy is imported |
| RA | `_larger` returns the t's p | 1 failed | `test_null_holds_for_skewed_prices` |
| RA2 | `run` uses `p = p_t` | 1 failed | same |
| RB1 | `max_quote_age` not in `PINNED` | 1 failed | `test_quote_age_is_fixed_per_family` |
| RB2 | `costs` not in `PINNED` | 1 failed | `test_costs_are_fixed_per_family` |
| RC | the pickler lets data through | 1 failed | `test_strategy_holding_a_dataset_is_refused` |
| RD | `del data` → `pass` | 1 failed | `test_getstate_cannot_reach_the_full_dataset` |
| RE | (my variant) the child runs `list(decisions(...))`, then sends every step | **survives** | P |
| RF | old id pattern | 1 failed | `test_bad_hypothesis_ids_are_refused` |
| RG | `PYTHONHASHSEED` not set | 1 failed | `test_isolated_passes_use_a_fixed_hash_seed` |
| X2 | no "read no signals, fills differ" flag | 1 failed | `test_placebo_that_differs_without_signals_is_flagged` |
| X3 | `passes()` ignores `placebo_problem` | 1 failed | `test_registry_passes_respects_a_flagged_placebo` |
| X5 | a trial can finish twice | 1 failed | `test_a_trial_finishes_once` |
| X6 | the other pass isn't stopped | survives | known, minor |
| X7 | a finish line goes to the latest trial | 1 failed | `test_interleaved_start_and_finish_lines_merge_by_id` |
| X11 | `side` may be a `str` subclass | 1 failed | `test_str_subclasses_are_refused` |
| X16 | the reuse flag checks the last access only | 1 failed | `test_reuse_is_flagged_after_a_refused_access` |
| X22 | `market_id` may be a `str` subclass | 1 failed | `test_str_subclasses_are_refused` |
| X23 | the paths row ignores the split | 1 failed | `test_report_flags_a_non_default_split` |
| N1 | `max(p_t, p_sim)` → `min` | 1 failed | `test_null_holds_for_skewed_prices` |
| N2 | `(hits + 1) / SIM_DRAWS` → `hits / SIM_DRAWS` (p can be 0) | **survives** | O |
| N3 | the B-C stop counts one sample too many | **survives** | O |
| N4 | `SIM_HITS = 5` | **survives** | O |
| N5 | ties and NaN count for the strategy (`t > observed`) | **survives** | O |
| N6 | the simulated test flipped (counts samples at or below the observed t) | 4 failed | `test_planted_edge_is_found` and 3 more |
| N7 | in-process dry run skipped | 1 failed | `test_strategy_holding_a_dataset_is_refused` |
| N8 | the parent drops the last fill of each step | 11 failed | many |
| N9 | the parent drops stale counts | 2 failed | `test_stale_quotes_are_not_filled`, `test_quote_age_boundary` |
| N10 | pins checked on `lines()` read outside the lock | 1 failed | `test_half_written_line_raises_registry_error`, for the wrong reason (no `checked()`) |
| N10b | pins checked on `checked()` read outside the lock | **survives** | Q |
| N11 | `name` read before `del data` | **survives** | Q |
| N12 | the simulation's null wins at 0.97 × cost | 1 failed | `test_null_holds_for_skewed_prices` |
| N14 | costs only refused when the new added cost is lower | 2 failed | `test_costs_are_fixed_per_family` and 1 more |
| N15 | `PYTHONHASHSEED="random"` | 1 failed | `test_isolated_passes_use_a_fixed_hash_seed` |

10's own table is reproduced: every RA-RG row and every X row is caught as 10 says, except my RE variant (which differs from 10's) and X6. New survivors: N2, N3, N4, N5, N10b, N11.

## Claims in 10, spot-checked

| # | claim | holds? | evidence |
|---|---|---|---|
| 1 | 427 passed, `tests/research` 115 | yes | suite above |
| 2 | B-C rule: stop at 50 hits with p = 50 / drawn, else (hits + 1) / 20,000; ties and NaN against the strategy | yes | `harness.py:207-220`; matches exact enumeration (O). Untested (N2-N5) |
| 3 | pins checked inside the lock; a field missing from an earlier trial isn't compared | yes in code, **lock placement untested** | `trials.py:158-162,279`; N10b survives |
| 4 | `del data` before `name`, `params` and pickling | yes in code, **`name` untested** | `harness.py:387-400`; N11 survives |
| 5 | "fills are final when made"; the rewriter finds every list "so renaming can't hide it" | **partly** | true against the strategy's own process; false against forged messages (L); the test finds only lists in frames (P) |
| 6 | the dry run "ignores every other pickling failure" | yes, and that is the hole | M |
| 7 | the hash seed is set only around starting the processes, then restored | yes | `passes.py:256-267`; RG and N15 caught |
| 8 | `_is_p` accepts numpy floats and refuses bools | yes | `trials.py:349-351` |

## Windows, by reading (not run)

What's most likely to break, in order:

1. **Spawn under the uv venv.** On Windows, `multiprocessing` spawns `sys._base_executable` and passes `__PYVENV_LAUNCHER__`. uv's `python.exe` in `.venv` is a redirector. If the child starts the base interpreter without the venv's site-packages, it can't `import pmscan`, and every isolated test fails with "died without a result". Watch `tests/research/test_isolation.py` first.
2. **Speed.** Each isolated pass starts a fresh interpreter, and spawn is slower on Windows. Expect the research suite to take noticeably longer than the Mac's 33s. A `LOCK_TIMEOUT` of 30s is fine for tests.
3. **`msvcrt.locking`** (`trials.py:240-253`). It locks 1 byte at offset 0 of the lock file, opened `a+b`, after `seek(0)`. It should work. Windows byte-range locks belong to a handle, so the Q test (a second handle tries to lock) works there too. A process that dies holding the lock releases it only when the OS closes the handle, which can take a moment.
4. **`connection.wait` on pipes** works for `PipeConnection`, and a dead child shows up as `EOFError` or `BrokenPipeError`. Only `EOFError` is caught at `passes.py:278`. A `BrokenPipeError` there would surface as a raw error, but the trial would still count.
5. **`PYTHONHASHSEED`** reaches the child through `os.environ`, which `CreateProcess` inherits. It should work. `test_isolated_passes_use_a_fixed_hash_seed` confirms it.

## Still unknowable without real data

- How much real weeks swing (A2's size), and how skewed the real cells are.
- How stale real quotes are at decision times, which decides `max_quote_age`.
- Everything in 07's and 09's lists.

## Decisions for the user

1. **The holdout shape** (open since 07): tail only, or interleaved weeks with `embargo_days` of at least 7 for H4.
2. **`max_quote_age` and `costs`.** 90 minutes is a placeholder. Also decide whether to fix them once for the whole log, not per family (R).
3. **A Windows run**: `uv run pytest` on the PC, after these fixes land.

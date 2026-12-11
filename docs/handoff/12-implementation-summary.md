# 12: fixes for review 11 (research harness)

Agent 2, on the Mac, 2026-12-11. Built from the Agent 2 prompt for 11 and `11-review-findings.md`. Start: `5ad1288`. Work was done in the `fix11` worktree (branch `fix11-work`), one commit per fix, each pushed. Landing on `main` with `gwt land` (`--no-ff`) comes after this file is committed.

**Count: 427 → 435 passed** under `uv run pytest`, and `tests/research` 115 → 123. That is 8 new test functions, one per name in the prompt, with no `parametrize`. Nothing is skipped or xfailed, and no test was deleted. The only edit that touches an existing test is fix 7's, which lives in `research_strategies.py`; no existing test function was changed.

Blind: nothing under `data/` was opened, and no `pmscan` command was run. Every number here comes from `make_world`, a hand-built `Dataset` or hand-built bets. Prototypes, probes, null runs and the mutation runner lived in this session's scratchpad. Tests write only under `tmp_path`.

## What changed, by finding

### K. Negative costs (critical), `c94fb35`

- `run` refuses `costs.added < 0`, `costs.fee_rate < 0` and non-finite values with a `ValueError`. That happens before the start line, in both modes.
- Test `test_negative_costs_are_refused` tries 9 bad `Costs` × 2 modes (−5c, −0.5 fee, −1e-9 on each, NaN and ±inf). Each is refused and no trial is logged. `Costs(0, 0)` still runs, and its bet's cost equals its mid.

### N. Settings that lie (important), `e71d54c`

- At the top of `run`, `type(max_quote_age) is timedelta` and `type(costs) is Costs` are required (otherwise `TypeError`). Then:
  - `max_quote_age = timedelta(seconds=float(...total_seconds()))`;
  - `costs = Costs(float(added), float(fee_rate))`;
  - the value checks (fix 1 and the quote age's ≥ 0) run on the rebuilt values;
  - only the rebuilt values are used after that: the start line, the passes, settlement and the report.
- Test `test_settings_must_be_plain_types`:
  - 11's `Liar(timedelta)` (reports 5,400s, never less than anything) and `ShiftyCosts(Costs)` (2c on the first read, −5c after), both modes, refused with no trial logged;
  - a plain `Costs` holding `Rebate(float)`, which is 0.02 but takes 5c off any price it's added to. It runs, the bet costs the honest 0.4 + 2c + fee, and the log records 0.02. This part fails if the rebuild is dropped (Nb below).

### A2. Week-correlated favourites (critical), `7749d8d`

**Method: the simulation gives each week a shared shock, sized from a 90% upper confidence bound on the week correlation.** I also prototyped the two routes 11 suggested, and both fail for the same reason. That reason is the key finding.

- **Why a plug-in estimate can't work.** The prompt's null is 0.95 bets at 16 weeks × 20, with each week's true win probability 0.99 or 0.91. Among its 75 samples that passed p ≤ 0.005 on today's code, the within-week correlation (ICC) estimate had a median of 0.002 against a true 0.034, and 31% were exactly 0. Weeks that all look alike are what make the t large, so the samples that pass by luck are the ones where the bets look independent. A simulation sized from the estimate gave 66 / 15 rejections (limits 55.9 / 13.9).
- **Why a guard can't work either.** The same samples don't look over-spread, so a guard on over-dispersion stays quiet on exactly the samples it needed to stop. Over all samples the planted edge's spread is close to the null's (variance ratio about 1.3 against 1.6), so a guard strict enough to matter would also block the edge.
- **What's in the code** (`harness.py`):
  - `week_icc(bets)`: the one-way ANOVA ICC of `won − cost` by ISO week, centred on the sample's own win rate. It returns the estimate and its one-sided upper bound at `WEEK_ICC_LEVEL = 0.90`, from the F distribution of the mean squares. (1, 1) when every week is alike inside but weeks differ; (0, 0) when no week has two bets.
  - `week_rho(bets, icc)`: the latent ρ of a one-factor Gaussian shock at which the bets' own same-week pairs have that correlation on average. Each pair's covariance is ∫₀^ρ φ₂(a_i, a_j; r) dr, by 24-node Gauss-Legendre over pairs of costs grouped to 0.5c, then bisection, capped at `MAX_RHO = 0.95`. Checked against `scipy.stats.multivariate_normal.cdf` to 4 decimals, at 5c, 50c, 80c and 95c.
  - `simulated_p(bets, seed, rho=0.0)`: with ρ > 0, bet i wins when √ρ·Z_week + √(1 − ρ)·e_i < Φ⁻¹(cost_i). It still wins with probability exactly its cost. With ρ = 0 the code path and the random stream are unchanged, so fix 4's exact values pin it.
  - `p_value` and `run` use `simulated_p(bets, rho=week_shock(bets)["rho"])`. `p_simulated` is that value, so `p_value == max(p_week_t, p_simulated)` still holds and `test_null_holds_for_skewed_prices` passes unchanged.
- **Recorded.**
  - The trial's `p_simulation` gains `"method": "week shock"`, `icc_level` and `max_rho`.
  - The headline gains `week_icc`, `week_icc_bound` and `sim_rho`.
  - The report row reads "simulated … with a week shock of latent correlation ρ, from the 90% upper bound … of the within-week correlation; estimate …".
- **Level.** 0.90 was set before any null was run with it, and not changed after.
- **Speed.** `week_of` is worked out once per date (`_week_columns`). The null's 6,000 p-values take 15.8s, against 11.2s before.
- **Test** `test_null_holds_for_week_clustered_prices`:
  - The null is exactly the prompt's. Today's code gives **75 / 26**, so the test failed before the fix (checked). After the fix it gives **24 / 12**, against limits of 55.9 / 13.9.
  - The planted edge: weeks at 0.99 or 0.95 against a price of 0.95, at 52 weeks × 20, seeds 0-49. It asserts at least 40 of 50 pass p ≤ 0.05, and **49 of 50** do, the same as on today's code.
  - The edge runs at 52 weeks because at 16 weeks only 32% pass, and only 46% even on the old independent simulation. A single 16-week seed would be a coin flip.

**Clustered and other nulls, before → after.** Rejections are counts of samples with p at or below α; the limit is n × (1.5α + 2·SE). Old code is a copy of `5ad1288`'s `src`, the new code is this branch, and both use seeds 0 to n−1. Shocks are two-point: each week draws one of the two win probabilities with equal chance. "Mixed" draws each bet's price uniformly in the range, and each week moves every bet's win probability up or down by k·min(c, 1 − c).

| null | weeks × bets | seeds | α = 0.05 | α = 0.01 | α = 0.005 | α = 0.001 |
|---|---|---|---|---|---|---|
| 95c, weeks 0.99 / 0.91 (the test's; 11's 0.95 ± 0.04) | 16 × 20 | 6,000 | 398 → 208 | **112** → 29 | **75** → 24 | **26** → 12 |
| same | 26 × 20 | 6,000 | 393 → 248 | **121** → 47 | 43 → 28 | **15** → 6 |
| 80c, weeks 0.90 / 0.70 (11's 0.80 ± 0.10) | 26 × 20 | 4,000 | 185 → 129 | 46 → 29 | 22 → 18 | **10** → 1 |
| 90c, weeks 0.96 / 0.84 (11's 0.90 ± 0.06) | 26 × 20 | 4,000 | 204 → 198 | 61 → 33 | 26 → 16 | 7 → 2 |
| 90c, weeks 0.99 / 0.81 (higher ICC, 0.09) | 16 × 20 | 4,000 | 207 → 100 | 64 → 11 | 33 → 5 | **11** → 3 |
| mixed 5-95c, k = 0.3 | 26 × 20 | 4,000 | 149 → 149 | 10 → 10 | 3 → 3 | 1 → 1 |
| mixed 80-97c, k = 0.4 | 16 × 20 | 4,000 | 211 → 177 | 59 → 30 | 24 → 12 | 7 → 4 |
| independent 95c (the skewed test's) | 12 × 10 | 2,000 | 25 → 25 | 0 → 0 | 0 → 0 | 0 → 0 |
| independent 50c | 12 × 10 | 2,000 | 96 → 102 | 23 → 24 | 5 → 5 | 1 → 1 |
| independent 5c | 12 × 10 | 2,000 | 50 → 50 | 5 → 5 | 2 → 2 | 0 → 0 |

The limits are 483.8 / 105.4 / 55.9 / 13.9 at 6,000 seeds, 327.6 / 72.6 / 38.9 / 10.0 at 4,000, and 169.5 / 38.9 / 21.3 / 5.8 at 2,000.

- **Bold** marks a count over its limit: 7 cells before the fix (the 80c one by a hair, 10 against 9.998), none after.
- 11 used seeds from 10,000 up, so its 26-week rates differ from mine.
- The 12 left at α = 0.001 on the test's null have 3-5 losses in 320 bets and at most one in any week. Nothing in the bets tells them apart from an edge with independent bets.

**Planted edge** (weeks 0.99 / 0.95 against 0.95, 400 seeds), share passing p ≤ 0.05, old → new:

| weeks | old | new |
|---|---|---|
| 16 | 46% | 32% |
| 26 | 66% | 56% |
| 52 | 93% | 91% |

That is the price of not being fooled by week swings: power drops when weeks are few.

### O. `simulated_p` pinned (important), `dca85a6`

Test `test_simulated_p_hand_values` (0.07s). It writes the week t out again by hand (`week_t_by_hand`, with ISO weeks from `date.isocalendar()`), and `exact_simulated_p` enumerates all 2ⁿ outcomes. Its cases:

- **11's first two enumeration cases**: 3 weeks × 2 at 50c gives exactly 27/64 = 0.4219, and 3 × 3 at 90c gives 0.7748. Both match 11. The mean of seeds 1-50 must be within 3 sd/√50 of exact.
  - A sample with no spread between weeks is +inf, −inf or NaN by the sign of its mean, as `_week_t` has it. Counting the all-lose sample as NaN gives 28/64, which is wrong.
- **A 4-week mixed-price case**, exact 0.1227. 11 didn't record the bets of its own 0.0580 case, so this one is mine, with prices 0.2-0.95 and one $2 stake.
- **The stop, by hand**: seed 0's uniforms replayed row by row. The 50th sample to reach t is the 124th drawn, so `simulated_p == 50 / 124` exactly, which is 11's 0.4032.
- **Ties**: two sure bets (cost 1.25 always "wins" and loses 20%) make every sample the observed one, so p = 1.0. With costs below 1, no case makes every sample tie.
- **The floor**: 10 weeks × 20 at 50c with one loss in even weeks gives p == 1/20,000 exactly.
- **The week shock's parts**:
  - `week_icc` on a hand case: residuals (.5, .5), (.5, −.5), (−.5, −.5) give F = 3, so the ICC is 0.5, and the bound comes from `f.ppf(0.10, 2, 3)`;
  - `week_rho(…, 0.034)` at 95c reproduces a binary correlation of 0.034 through `multivariate_normal.cdf`.
- The test uses the literals 50 and 20,000, not `SIM_HITS`/`SIM_DRAWS`, so N4 can't move the expectation with it.

### L. The parent checks what a pass sends (important), `bcc8b43` and `68995cb`

- **Bytes only.** The child sends `pickle.dumps(message)` with `send_bytes`, and the parent reads with `recv_bytes`.
  - The parent unpickles with `_FromPass`, whose `find_class` allows exactly `pmscan.research.passes.Fill`, `datetime.datetime`, `datetime.timedelta`, `datetime.timezone`, and 33 named built-in exception classes (`_BUILTIN_ERRORS`). There is no general `builtins`.
  - Bytes that won't read raise `ChildProcessError("… sent bytes the harness won't read (UnpicklingError: research_strategies.plant isn't something a pass may send)")`.
  - Messages must have one of four shapes; anything else is refused.
- **Exceptions.** Built-ins come back through the same unpickler. The harness's own `OrderError` and `LookaheadError` are sent as `(name, message)` and rebuilt from a fixed table, `_OWN_ERRORS`, without unpickling. That keeps the 4 existing tests that expect `OrderError` from an isolated pass unchanged; under the prompt's literal wording they would become `ChildProcessError`. Any other exception becomes `ChildProcessError` with the summary and the traceback as a note.
- **The parent remakes every fill** (`_Referee`, one per pass):
  - Steps are matched in order to the pass's decision times, from the parent's own world (`decision_times`, now shared with `decisions`).
  - For each fill: `t` must equal that step's time. The parent then calls the real `fill()` with `Order(market_id, side, size)` on its own `View` at `t`, which checks that the market is bettable and open, the side, that size is finite and above 0, the quote, staleness, and cost < 1. `size`, `mid` and `quote_age_min` must be floats equal to what the parent got.
  - The parent keeps its own `Fill`, not the one sent.
  - Too many steps, or "done" before the last decision, also raises.
  - A mismatch raises `ChildProcessError`, and the trial counts as raised.
- **Still self-reported**: `reads` and `stale` (type-checked as ints ≥ 0). The docs say so, including that a forged `reads > 0` dodges the X2 flag. A pass that reads `view._data` in its own process can still order the winning side at the right time and price; that's deliberate cheating the parent can't see, and it's documented.
- **A regression this introduced, and its fix (`68995cb`).** The restricted reader and the float/datetime checks refused honest data in other types.
  - Probe: `buy_every_yes`, isolated, on worlds with `np.float64` mids, or with `ZoneInfo("UTC")` and `ZoneInfo("America/New_York")` times. On `5ad1288` all three run (240 bets). Before `68995cb`, all three raised `ChildProcessError` (numpy scalar, or `builtins.getattr` from `ZoneInfo`'s pickle) *after* the start line, which logged a raised trial and raised the family's bar.
  - Fix: `fill()`, which the pass and the parent both call, now builds the `Fill` with `float(mid)` and the decision time as a plain `datetime` in `timezone.utc` (`_plain_utc`). The allowlist is unchanged, and the parent's comparison still holds because both sides compute the fill the same way.
  - Pinned inside `test_forged_child_messages_are_refused` (no new function): numpy-mid and New York-time worlds give exactly the same bets as the plain world, with `float` mids and UTC times. Reverting either half (FT1, FT2) turns it red.
  - Still refused: a strategy's own exception holding numpy values or `ZoneInfo` objects arrives as `ChildProcessError`, with its summary and traceback.
- **Minor hardening.** A dead pipe raising `OSError` (`BrokenPipeError`, `ConnectionResetError`; 11's Windows item 4) is treated like `EOFError`.
- **Probe on today's code.** `Backdater` wins 780 of 780 (p = 0.00005) and passes. `ParentForger` wins 800 of 800 and passes. The exception route runs `plant()` in the parent. After the fix, all three raise `ChildProcessError`, and `plant()` never runs in the parent.
- **Test** `test_forged_child_messages_are_refused` (2.5s): 11's `Backdater` and `ParentForger` (both routes), plus `ForgesOneFill(what)`. Each forgery is caught by exactly one check, matched on that check's message, so dropping one check fails it (L4-L8 below):
  - `closed`: a market that already resolved;
  - `stale`: a 21-hour-old quote;
  - `mid` + 1c;
  - `age` + 1 min;
  - `size` NaN;
  - `extra`: an empty step;
  - `short`: says done after one decision.
- The test also checks `PLANTED == []` in the parent, and that every trial is "raised: ChildProcessError".

### M. The dry run looks past a lambda (important), `8fa074b` and `3f0ef1d`

- `_Guard(dry_run=True)`, used only in process, now stands in for these instead of stopping at them:
  - every `FunctionType`: its closure cells, defaults, kwdefaults and `__dict__`;
  - a class that can't be imported by name (`_importable`): its namespace;
  - any object whose `__reduce_ex__` raises: its `__dict__` and slots (`_held`).
- For everything else it returns the object's own `__reduce_ex__` result, so `__getstate__` runs once, as before.
- Modules are skipped, and module globals aren't looked at, as before. A broken reduction still ends the check (documented).
- The isolated path (`pickled`) is unchanged.
- The stand-in function itself is let through by name. Without that, it stood in for itself forever: an infinite recursion that the old `except Exception: pass` swallowed silently. Caught by the existing closure test.
- **Test** `test_in_process_dry_run_sees_past_a_lambda`:
  - `KeyThenHistory` (in `research_strategies.py`) with a lambda key then a `Dataset`, then the same with a `threading.Lock`, a local-class instance holding the data, a lambda with an `Outcome` list in its `__dict__`, and a lambda whose default holds the data (added in `3f0ef1d` after M1 survived). All five are refused in process, with 0 trials logged.
  - The lambda with plain values still runs: 80 bets.

### P. The fill-rewrite test finds lists no frame names (important), `038be62`

- `FillRewriter` (in `research_strategies.py`; the test function itself is unchanged) now collects lists from the frames and from `gc.get_objects()`.
- It rewrites each resolved market's fill to the side that won, *and* to that side's mid from the same quote. A rewritten fill is therefore one the strategy could have made then, so fix 5's checks accept it, and the test still sees the flip through the bet sides rather than through a `ChildProcessError`.
- Checked by hand on a copy with the RE variant (the child runs `list(decisions(...))`, then sends). The test fails on `{'no', 'yes'} == {'no'}`.
- The test takes 3.7s.

### Q. Untested guards (important), `07322a7` and `b50b766`

- **`test_pins_are_checked_inside_the_lock`** (`test_trials.py`).
  - It wraps `trials._check_pinned` with `monkeypatch`. The wrapper opens the lock file through a second handle and tries `_try_lock`; it records whether that failed, releases if it got the lock, then calls the real check.
  - It covers `append`, `_start`, and a refused `append` (costs).
  - All three must find the lock held, and the refused one isn't counted.
  - N10b turns it red.
- **`test_strategy_attributes_cannot_reach_the_full_dataset`** (`test_isolation.py`).
  - `NamedFromTheStack` has `name` and `params` properties. Each looks only at frames of `harness.run` and records which property looked and the latest `Dataset` date there.
  - Both modes. Both properties must have looked, and found something; nothing may be on or after 06-20.
  - N11 turns it red.

### Docs, `1f2d8bb`

`docs/research-harness.md` now covers:
- the parent's checks and the restricted unpickler, in the table and in the "doesn't do" list, with what's still trusted (`reads`, `stale`, `view._data`);
- negative and non-finite costs refused;
- plain `Costs` / `timedelta`, rebuilt;
- the dry run's new reach and its limits;
- the week shock: model, bound, why not the estimate or a guard, the synthetic null results, the power cost and its limits;
- the ±inf / NaN rule for samples with no spread;
- which exceptions come back as themselves;
- the new trial fields;
- `PYTHONHASHSEED` set in `os.environ` for the whole process while passes start, so runs shouldn't be started from threads (11's R).

## Mutation re-check

The runner is 09's appendix, rebuilt in this session's scratchpad (11's own copy wasn't available to me), with two extensions: a mutation may make several edits, and edits may touch test files. It works on a fresh `git archive` of `src`, `tests` and `pyproject.toml` at `1f2d8bb`, the last code and docs commit. For each mutation it asserts that every pattern occurs exactly once and that the file changed, then runs `tests/research` with `-c <copy>/pyproject.toml --rootdir <copy> -p no:cacheprovider` and a pre-created `--basetemp`, 5 at a time.

**Copies.** The first run used `1f2d8bb`. M0-M3 were rerun on `3f0ef1d`'s `src` with the updated tests. M0, MX, L1-L9, FT1 and FT2 were rerun on a fresh archive at `68995cb`, after fix 5's regression fix, and every result matched the first run, with FT1 and FT2 caught as well. The table gives the latest result for each.

MX proves the copy is imported. L1-L9, FT1, FT2, RE and RC change code that runs in, or decides what reaches, the spawned child or the parent's reading of it, and they turn red, so the children use the copy too.

**Result: every fix, reverted, turns its own test red, and all seven of 11's survivors are now caught.** One mutation (M1) survived the first run. It showed a missing case, which `3f0ef1d` adds, and M0-M3 were rerun on a fresh copy with that test.

| id | mutation | result | caught by |
|---|---|---|---|
| M0 | none (control) | 123 passed (115 before this round) | |
| MX | `raise ImportError` at the top of the copied `strategy.py` | 5 collection errors | proves the copy is imported |
| K | the costs check is `if False:` (fix 1 reverted) | 1 failed | `test_negative_costs_are_refused` |
| Na | the plain-type check is `if False:` | 1 failed | `test_settings_must_be_plain_types` |
| Nb | no rebuild of `max_quote_age` and `costs` | 1 failed | `test_settings_must_be_plain_types` (the `Rebate` part) |
| A2 | `p_value` simulates independent bets again (fix 3 reverted) | 2 failed | `test_null_holds_for_week_clustered_prices`, and `test_null_holds_for_skewed_prices` (its run no longer matches `p_value`) |
| A2b | only `run` simulates independent bets again | 1 failed | `test_null_holds_for_skewed_prices` (the call-site check) |
| A2c | the shock is sized from the ICC estimate, not the bound | 1 failed | `test_null_holds_for_week_clustered_prices` |
| N2 | `(hits + 1) / SIM_DRAWS` → `hits / SIM_DRAWS` (p can be 0) | 1 failed | `test_simulated_p_hand_values` |
| N3 | the stop counts one sample too many | 1 failed | `test_simulated_p_hand_values` |
| N4 | `SIM_HITS = 5` | 1 failed | `test_simulated_p_hand_values` |
| N5 | ties and NaN count for the strategy (`t > observed`) | 2 failed | `test_simulated_p_hand_values`, `test_null_holds_for_week_clustered_prices` |
| L1 | `find_class` allows everything (`super().find_class`) | 1 failed | `test_forged_child_messages_are_refused` |
| L2 | messages read with plain `pickle.loads` | 1 failed | same |
| L3 | exceptions read with plain `pickle.loads` | 1 failed | same |
| L4 | no check that a fill's `t` is its step's decision time | 1 failed | same (`Backdater`) |
| L5 | no check of size, mid and quote age against the parent's fill | 1 failed | same (`mid`, `age`) |
| L6 | no check that the parent's fill isn't stale | 1 failed | same (`stale`) |
| L7 | no check for steps past the last decision | 1 failed | same (`extra`) |
| L8 | no check that "done" comes after the last decision | 1 failed | same (`short`) |
| L9 | `OrderError` and `LookaheadError` not rebuilt by name | 4 failed | `test_only_order_instances_are_accepted`, `test_bad_sizes_are_refused`, `test_fill_costing_a_dollar_or_more_is_refused`, `test_fill_refuses_bad_side_and_missing_quote` |
| FT1 | a fill keeps the data's mid type (no `float(mid)`) | 1 failed | `test_forged_child_messages_are_refused` (the numpy-mid world) |
| FT2 | a fill keeps the data's time type (no `_plain_utc`) | 1 failed | same (the `ZoneInfo` world) |
| M1 | the dry run stands in only for functions with a closure | survived the first run; **1 failed** on the rerun | `test_in_process_dry_run_sees_past_a_lambda` (the lambda-default case, `3f0ef1d`) |
| M2 | an object pickle refuses ends the dry run (`raise`) | 1 failed | same |
| M3 | a class defined in a function isn't looked into | 1 failed | same |
| RE | (11's variant) the child runs `list(decisions(...))`, then sends every step | 2 failed | `test_past_fills_cannot_be_rewritten` (on the sides), and `test_forged_child_messages_are_refused`: `Backdater`'s steps now arrive before any of the child's, line up with the first decisions, where they are valid fills, and are stopped only by the step count ("more decisions than the 80") |
| N10b | pins checked on `checked()` read outside the lock | 1 failed | `test_pins_are_checked_inside_the_lock` |
| N11 | `name` read before `del data` | 1 failed | `test_strategy_attributes_cannot_reach_the_full_dataset` |
| RA | `_larger` returns the t's p | 2 failed | `test_null_holds_for_skewed_prices`, `test_null_holds_for_week_clustered_prices` |
| N1 | `max(p_t, p_sim)` → `min` | 2 failed | same two |
| RC | the pickler lets a `Dataset` or `Outcome` through | 2 failed | `test_strategy_holding_a_dataset_is_refused`, `test_in_process_dry_run_sees_past_a_lambda` |
| RD | `del data` → `pass` | 2 failed | `test_getstate_cannot_reach_the_full_dataset`, `test_strategy_attributes_cannot_reach_the_full_dataset` |

Run times were 69-85s each, with five running at once. Not rerun this round: the other rows of 10's and 11's tables (RB1, RB2, RF, RG, the X rows, N6-N9, N12, N14, N15). Their tests are unchanged and pass (M0), but that doesn't show each of those mutations would still be caught.

## Test counts and timings

On the Mac, with nothing else running for the measured runs. "Before" for `tests/research` is a `git archive` copy of `5ad1288` run the same way as the mutations. The full suite can't run from such a copy (it needs `config.toml`), so its "before" is this session's first run in the worktree.

| | before (`5ad1288`) | after |
|---|---|---|
| `uv run pytest` | 427 passed in 79.4s | 435 passed in 82.7s |
| `tests/research` | 115 passed in 31.5s | 123 passed in 64.5s |

The slowest tests after the change:

| test | time | note |
|---|---|---|
| `test_null_holds_for_week_clustered_prices` | 18.8s | new; 6,000 null p-values plus 50 52-week edge samples. The prompt expected about 12s, which was the null part on today's code |
| `test_null_holds_for_skewed_prices` | 7.7s | was 3.4s: with a bound above 0, independent nulls now use the shock's normal draws |
| `test_past_fills_cannot_be_rewritten` | 3.7s | was 0.54s; it now walks `gc.get_objects()` at every decision |
| `test_forged_child_messages_are_refused` | 3.0s | new; 10 forgeries plus 3 honest runs |

The other five new tests take under 1.5s each. A strong-edge run pays the full 20,000 simulated samples with normal draws: on the 52-week, 1,040-bet edge it is about 0.13s per `simulated_p`.

## Skipped, and why

- **11's third enumeration case** (4 weeks, mixed prices, exact 0.0580). 11 doesn't list its bets, so the test uses my own 4-week mixed case (exact 0.1227).
- **The tie case uses costs above 1.** No sample is a sure tie when costs are below 1. The bets are sure "wins" that lose 20%.
- **`OrderError` and `LookaheadError` come back by name, not through the unpickler.** Without that, 4 existing tests would have needed rewriting, which the prompt forbids. Nothing outside the allowlist is ever unpickled.
- **Keeping the parent's own `Fill` rather than the one sent** has no test that tells them apart. When every check passes they are equal field by field, so the difference only matters for extra attributes, which settlement never reads.
- **`reads` and `stale` stay self-reported**, as the prompt says. Documented.
- **X6** (the other pass isn't stopped) still has no test, as in 10 and 11.
- **11's R:**
  - `SIM_SEED` is left fixed;
  - the hash-seed race is documented, not locked;
  - whether `max_quote_age` and `costs` are pinned once for the whole log is the user's decision (below).
- **`passes_bar` requiring `isolated`** (11, M, optional). Not done; it wasn't in the prompt.
- **Windows** is still not run. On reading, fix 5 changes nothing platform-specific: `send_bytes`/`recv_bytes` work on `PipeConnection`, and the extra `OSError` catch covers 11's `BrokenPipeError` point. Fix 8's lock test uses `_try_lock` from a second handle, which 11 expects to work with `msvcrt.locking`.
- **`ROADMAP.md`** isn't updated, because the prompt forbids it, although `AGENTS.md` asks for it. Agent 0 should add this session's row: review 11's fixes done, 435 tests, Windows run pending.

## Needs the user

1. **The holdout shape** (open since 07): tail only, or interleaved weeks with `embargo_days` of at least 7 for H4.
2. **`max_quote_age` and `costs`.** 90 minutes and 2c are still placeholders. Also decide whether to fix them once for the whole log instead of per family (11's R).
3. **How much power to give up for week swings.** The bound costs power when weeks are few: a 2c edge on 95c favourites with week swings is found 32% of the time at 16 weeks, 56% at 26 and 91% at 52. `WEEK_ICC_LEVEL` is 0.90, set before seeing any numbers. Changing it is a choice about the trade-off, to make before real data, not after.
4. **A Windows run**: `uv run pytest` on the PC, especially `tests/research/test_isolation.py`, whose isolated tests now include the forged-message test, and the lock tests in `test_trials.py`.

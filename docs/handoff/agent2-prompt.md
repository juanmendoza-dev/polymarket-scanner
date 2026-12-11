# Agent 2: fix review 11 (research harness)

You are **Agent 2**, the implementer. Read `AGENTS.md`, `docs/handoff/agents.md`, then `docs/handoff/11-review-findings.md` (the evidence for every item below) and `docs/handoff/10-implementation-summary.md`. Start from `main` after pulling.

## Rules

- **Blind.** Don't open `data/`. Don't run `pmscan backtest`, `check`, `scan`, `score` or `datacheck`. Synthetic data only. Put no results in any file.
- **You may touch:** `src/pmscan/research/*`, `tests/research/*`, `docs/research-harness.md`, and your summary.
- **You may not touch:** `src/pmscan/weather/rule.py`, `tests/weather/test_golden.py` and its fixtures, `tests/weather/test_leaks.py`, `ROADMAP.md`, `AGENTS.md`.
- Offline tests only, always `uv run`. No network, wallet, keys or orders.
- **Git:**
  - work in a worktree (`gwt new fix11`);
  - one small signed commit per fix, pushed each time, plain words, no AI attribution;
  - land with `gwt land fix11` (`--no-ff`, never squash), and never force-push `main`;
  - if a push returns 403, tell the user.
- Don't rewrite existing tests to make them pass. The only allowed edit to an existing test is the one in fix 7.

## Fixes, in this order

1. **K, negative costs (critical).** `run` refuses `costs.added < 0`, `costs.fee_rate < 0`, and non-finite values, before the start line. New test: `test_negative_costs_are_refused` (no trial logged).
2. **N, settings that lie.** At the top of `run`:
   - require `type(max_quote_age) is timedelta` and `type(costs) is Costs`;
   - rebuild plain values, `timedelta(seconds=float(...total_seconds()))` and `Costs(float(added), float(fee_rate))`;
   - use only the rebuilt values from then on.

   New test: `test_settings_must_be_plain_types`, with 11's `Liar` and `ShiftyCosts`.
3. **A2, week-correlated favourites (critical).** You pick the method. Either:
   - a p that holds when bets in a week share a shock, for example a simulation with a week-level shock sized from the observed spread of the week totals;
   - or a guard: when the week totals are more spread out than independent bets would give, the run can't pass, and a report row says why.

   New test: `test_null_holds_for_week_clustered_prices`.
   - **Null:** price 0.95, 16 ISO weeks × 20 bets, $1 bets, zero cost. Each week draws one true win probability, 0.99 or 0.91 with equal chance, and every bet that week wins with it. Seeds `random.Random(s)` for s in 0..5999, judged by `p_value`.
   - **Limit:** at α = 0.005 and 0.001, rejections ≤ 6000 × (1.5α + 2·sqrt(α(1−α)/6000)), which is 55.9 and 13.9.
   - **Calibrated by Agent 1:** today's code gives **75** and **26**, so this test must fail before your fix (check it). It takes about 12s.
   - **Planted edge:** a planted edge built with the same week shocks (true win probability 0.99 or 0.95 instead of 0.99 or 0.91) must still pass the bar in a `run` or on `p_value` at α = 0.05. Put it in the same function. A guard that refuses every over-dispersed sample would block every real weather result, so the guard route has to meet this too.
   - `test_null_holds_for_skewed_prices` must still pass unchanged. Record the method in the trial.
4. **O, pin `simulated_p`.** New test: `test_simulated_p_hand_values`:
   - 11's three exact-enumeration cases (mean over about 50 seeds within 3 sds of the exact value);
   - a tie case, p = 1;
   - a floor case, p == 1 / `SIM_DRAWS`, never 0;
   - a B-C stop checked by hand.

   It must fail under 11's N2, N3, N4 and N5.
5. **L, the parent trusts the child.**
   - Messages and exceptions travel as bytes (`send_bytes`/`recv_bytes`). They are unpickled with a restricted `Unpickler` whose `find_class` allows exactly `pmscan.research.passes.Fill`, `datetime.datetime`, `datetime.timedelta`, `datetime.timezone` and a named list of built-in exception classes. Nothing else: never `builtins` in general (`eval`, `getattr` and `__import__` live there). Any other exception becomes `ChildProcessError` with the summary and traceback text.
   - `reads` and `stale` stay self-reported by the child. A forged `reads > 0` dodges the X2 flag. Say so in the docs; no fix needed.
   - The parent checks every fill against its own world, decision by decision, in time order:
     - the market is bettable and open at `t`;
     - `t` is the decision time of that step;
     - `mid` and `quote_age_min` equal what `fill()` gives for that side at `t`;
     - `size` is finite and above 0.
   - A mismatch raises, and the trial counts as raised.

   New test: `test_forged_child_messages_are_refused`, with `Backdater` and `ParentForger` from 11, added to `research_strategies.py`.
6. **M, the dry run misses data behind a lambda.** `check_holds_no_data` puts a stand-in in place of every `FunctionType`, not only closures, and carries on past other unpicklable objects (for example by recursing into `__dict__`/slots) rather than stopping. New test: `test_in_process_dry_run_sees_past_a_lambda`, with `KeyThenHistory(lambda ..., data)` and `isolate=False`: refused, 0 trials.
7. **P, the fill-rewrite test.** In `test_past_fills_cannot_be_rewritten`, make the rewriter also search `gc.get_objects()` for lists of `Fill` (11's `GcRewriter`). No new function. It must fail when the child runs `list(decisions(...))` and only then sends.
8. **Q, untested guards.**
   - `test_pins_are_checked_inside_the_lock`: it must fail if `_check_pinned` reads trials outside the lock. One way: wrap `_check_pinned` so that it tries a non-blocking lock on the lock file from a second handle and asserts that the attempt fails.
   - `test_strategy_attributes_cannot_reach_the_full_dataset`: a `name` property and a `params` property that look only at `harness.run`'s frames. No holdout date may be found.
9. **Docs.** Update `docs/research-harness.md` for each fix: what the parent now checks, the new p method or guard, the plain-type settings. Also note that `PYTHONHASHSEED` is set process-wide while passes start, so don't start runs from threads.

## End state

- **Count**: 8 new test functions, no `parametrize`. `uv run pytest` gives **435 passed**, and `tests/research` gives **123 passed**. Nothing skipped, nothing deleted.
- **Mutation re-check**: use 11's runner, from your scratchpad, on a fresh copy.
  - Revert each fix and show that its own test turns red. Each mutation's pattern must occur exactly once.
  - Include M0 (115 → 123 passed) and MX.
  - Also rerun 11's survivors (RE variant, N2, N3, N4, N5, N10b, N11): each must now be caught.
- **Summary**: write `docs/handoff/12-implementation-summary.md`:
  - what changed, by finding, with commits;
  - the clustered-null rates before and after;
  - the mutation table;
  - test counts and timings;
  - anything skipped, and why.

  Commit it, push, land.

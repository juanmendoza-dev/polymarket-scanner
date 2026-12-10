# Agent 2: fix review 09's findings (research harness)

You are **Agent 2** (Opus, extra high). Agent 1's review is `docs/handoff/09-review-findings.md`; the evidence and the probes are there. Read `AGENTS.md`, `docs/handoff/agents.md`, then 09. Skim `08-implementation-summary.md` for what the last round built. Verify as you go: 09 can be wrong.

## Rules

- **May touch:** `src/pmscan/research/*`, `tests/research/*`, `docs/research-harness.md`, and the new `docs/handoff/10-implementation-summary.md`.
- **May not touch:** `src/pmscan/weather/rule.py`, `tests/weather/test_golden.py` and its fixtures, `tests/weather/test_leaks.py`, `ROADMAP.md`, `AGENTS.md`. Don't change any other weather code either; no finding asks for it.
- **Blind:**
  - never open `data/`
  - never run `pmscan backtest`, `check`, `scan`, `score` or `datacheck`
  - no results in any file
  - synthetic data only
  - tests never write to the repo's `data/`: use `tmp_path`, and monkeypatch default paths when a test needs them
- **Tests stay offline.** Always `uv run`, never bare `python` or `pip`. One named test function per item below, no `parametrize`.
- **Git:**
  - pull first
  - work in a worktree (`gwt new <lane>`, as in the global rules)
  - one small signed commit per fix, plain human message, no AI attribution; push after each
  - land with `gwt land <lane>` when green (`--no-ff`, never squash); never force-push `main`
  - a 403 on push means tell the user

## Fixes, in order

1. **A (critical): p-value for skewed payoffs.** `one_sided_p` over-rejects for favourite bets (0.95 price: 2.8-3.5× nominal at p ≤ 0.005). Pick a method that holds, for example the larger of the cluster-t p and a p simulated under the no-edge null (each bet wins with probability equal to its cost per share, seeded). Keep `MIN_WEEKS`. Rewrite `test_one_sided_p_hand_value` only if the method changes what it pins, and say so in 10. Test: `test_null_holds_for_skewed_prices`. No-edge null at prices 0.05, 0.5 and 0.95, 12 weeks × 10 bets, α = 0.05 and 0.005. The rejection rate must be ≤ 1.5·α + 2 binomial SEs for the seed count. Keep it under about 10s.
2. **B (critical): pin `max_quote_age` and `costs` per family**, inside the registry lock, as `split_sha` is pinned. Earlier trials without the field aren't compared. Add a report row when either differs from the default. Tests: `test_quote_age_is_fixed_per_family`, `test_costs_are_fixed_per_family`.
3. **C: refuse a strategy that holds a `Dataset`.** Pickle through a `Pickler` whose `reducer_override` raises `TypeError` for `Dataset` and `Outcome`. Do a dry run in `isolate=False` mode too. Refuse before the start line. Test: `test_strategy_holding_a_dataset_is_refused` (0 trials logged).
4. **D: no full `data` on the stack while strategy code runs.** In `run`, build `visible`, then drop the `data` reference, then pickle. Fix the wording in `passes.py` and the docs: loading through `sealed.visible()` is what keeps holdout rows out of the process. Test: `test_getstate_cannot_reach_the_full_dataset`. Use a strategy whose `__getstate__` looks only at frames whose code is `harness.run` and records the latest date of any `Dataset` there; it must see no holdout date.
5. **E: fills are final when made.** In isolated mode, the child sends each decision's fills, stale count and reads to the parent before the next decision, and the parent builds the `Pass`. In-process mode keeps working; its report row adds that the strategy can alter fills. Test: `test_past_fills_cannot_be_rewritten` (09's `FillRewriter`; every settled bet keeps the side it was ordered with).
6. **F: ids with leading zeros.** Regex `H(0|[1-9][0-9]*)(\.[a-z0-9_-]+)*`. Add `"H04"` and `"H004.a"` to `test_bad_hypothesis_ids_are_refused`. That is not a new test.
7. **G: fixed hash seed in spawned passes.** Set `PYTHONHASHSEED` in the environment only around `proc.start()`, restore it after, and record `hash_seed` in the trial. Add 09's `SetOrder` to `research_strategies.py`. Test: `test_isolated_passes_use_a_fixed_hash_seed` (two isolated runs: identical bets, no `placebo_problem`).
8. **H: tests for the surviving mutations.** One test each:
   - `test_placebo_that_differs_without_signals_is_flagged` (X2)
   - `test_registry_passes_respects_a_flagged_placebo` (X3)
   - `test_interleaved_start_and_finish_lines_merge_by_id` (X7)
   - `test_a_trial_finishes_once` (X5)
   - `test_str_subclasses_are_refused` (X11 and X22, side and market id)
   - `test_reuse_is_flagged_after_a_refused_access` (X16)
   - `test_report_flags_a_non_default_split` (X23)
9. **I (minor, do if cheap, no new tests needed):**
   - a clearer message when the parent can't unpickle a child's exception
   - the "define it in a .py module" text only as a possible cause
   - stop the other pass when one fails
   - `_is_p` accepts `numbers.Real` (numpy float32)
   - a warning for interleaved weeks with `embargo_days=0`

Update `docs/research-harness.md` for all of the above.

## End state

`uv run pytest`: **427 passed** (413 + 14 new). `tests/research`: **115 passed**. Nothing skipped or xfailed, and no test deleted. If you add or merge a test, give the new count and the reason in 10.

## Mutation re-check

Use the runner in 09's appendix: a fresh copy per mutation, the pattern asserted to occur exactly once, and `tests/research` run with `-c <copy>/pyproject.toml --rootdir <copy>`.

- Include M0 and MX.
- Revert each of fixes 1-7 and show that its test goes red.
- Re-run 09's survivors X2, X3, X5, X7, X11, X16, X22 and X23, and show each is caught.

## Deliverable: `docs/handoff/10-implementation-summary.md`

- Per finding: what changed, the commit, the tests.
- The mutation table.
- The before and after test counts and timings.
- What you skipped, and why.
- What needs the user: the holdout shape, the `max_quote_age` value, and a Windows run.

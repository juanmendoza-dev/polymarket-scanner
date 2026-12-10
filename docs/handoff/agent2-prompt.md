# Agent 2: fix the research harness (review 07)

You are **Agent 2** (Opus, extra high thinking), the implementer. You build from this prompt only and have no memory of the review chat. Agent 1 reviewed `src/pmscan/research/` and found 7 critical and 11 important problems. You fix them in small commits and write a numbered summary.

## Read first, in order

1. `AGENTS.md`: project rules and the things that bite.
2. `docs/handoff/07-review-findings.md`: the findings. Each has evidence and a suggested fix. Finding numbers below refer to it.
3. `docs/research-harness.md`: what the harness promises. Update it when behaviour changes.
4. `src/pmscan/research/strategy.py`, `harness.py`, `holdout.py`, `trials.py`, `synthetic.py`, then `tests/research/*`.

## Rules

- **May touch:** `src/pmscan/research/*`, `tests/research/*`, `docs/research-harness.md`, and the new `docs/handoff/08-implementation-summary.md`.
- **May not touch:** `src/pmscan/weather/rule.py`, `tests/weather/test_golden.py` and its fixtures, `tests/weather/test_leaks.py`, `ROADMAP.md`, `AGENTS.md`. No other weather code changes: no finding asks for one.
- **Blind:**
  - never open `data/`
  - never run `pmscan backtest`, `check`, `scan`, `score` or `datacheck`
  - no results, profit or win rates in any file
  - synthetic data only
  - tests must never write to the repo's `data/`; pass `tmp_path` paths, and when testing default paths, check them without writing
- **Tests stay offline** and run under `uv run pytest`. Always `uv run`, never bare `python` or `pip`. On this Mac, scripts outside pytest may need `PYTHONPATH=src`.
- **Git:**
  - pull first
  - one small commit per fix, plain human message, no AI attribution or co-author lines, signed (never `--no-gpg-sign`)
  - push after each commit; never force-push `main`
  - you work alone, so commit on `main`; if you do use a branch, merge with `--no-ff` only, never squash
  - a 403 on push means tell the user; don't switch GitHub accounts

## Fixes, in this order

Every named test is **new**, one test function each, no `parametrize`, so the count is exact. Existing tests may only change where stated. None may be deleted.

**Critical**

1. **#1 Every run is counted** (`trials.py`, `harness.py`).
   - Write a hash-chained "started" record before the first pass; it counts toward the family from then.
   - Finish with a result record, or a `raised: <ExceptionType>` record from a `finally` that catches `BaseException` and re-raises.
   - `count()` counts started trials. `trials()` returns one merged dict per trial with a `status`.
   - `append` stays a one-line complete record that counts as started, so the existing `test_trials.py` tests hold. `run` uses separate start and finish calls (two lines, merged by `trials()`).
   - Flip `test_harness.py:86` to expect one trial with status `raised`.
   - New tests: `test_raising_run_is_counted`, `test_interrupted_run_is_counted` (KeyboardInterrupt, re-raised).
2. **#2 No fills at stale quotes** (`harness.py`).
   - `run(..., max_quote_age=timedelta(minutes=90))`, recorded in the trial.
   - An order whose latest quote at `t` is older is not filled. It is counted as `stale` in the report and headline, like `unsettled`.
   - Report the median and max quote age of fills.
   - New tests: `test_stale_quotes_are_not_filled` and `test_quote_age_boundary` (exactly `max_quote_age` old fills; 1µs older doesn't).
     - Use 07's two strategies on `make_world(edge_sd=0)`: buy the side the `late` signal says, or the side the price moved, on markets whose `decide_at < view.t`.
     - Assert 0 bets, `stale` equal to the orders, and `passes_bar` false.
3. **#3 Orders are copied at commit** (`harness.py`).
   - Accept only `type(o) is Order` (`OrderError` otherwise).
   - Copy `market_id`, `side` and `size` into `Fill` as plain values; `_settle` reads only the `Fill`.
   - Size must be a finite float above 0 and not a bool.
   - New tests:
     - `test_only_order_instances_are_accepted`
     - `test_settlement_uses_the_committed_order`: keep an `Order`, change its side with `object.__setattr__` at a later decision, and assert the bets keep the original side
     - `test_bad_sizes_are_refused`: inf, nan, True, 0, −1
4. **#4 No state across passes or trials** (`harness.py`).
   - By default, run each pass in a fresh interpreter (`multiprocessing.get_context("spawn")`). Strategies must then be picklable: give a clear error for closures and lambdas.
   - Keep an in-process mode (`isolate=False`) for tests that observe through closures. The report and the trial line must say `isolated: false`.
   - In both modes, flag the placebo as broken when it has 0 bets while the real pass has bets, or when a "not informative" placebo's fills differ from the real fills.
   - Existing tests whose strategy is a nested function or closure may pass `isolate=False`. That covers `peeker`, `cheat`, `stale`, `cheap_yes`, `looker`, `historian`, `strat` and `spy`; under spawn they wouldn't pickle.
   - New tests:
     - `test_class_level_state_does_not_reach_the_placebo` (class-level `seen = set()`)
     - `test_module_cache_does_not_carry_to_the_next_trial`: module-level dict of resolved outcomes, `make_world(edge_sd=0)`, two runs; assert the second doesn't pass the bar
     - `test_placebo_with_no_bets_is_flagged` (in-process)
     - `test_instance_state_starts_fresh_each_pass`
5. **#5 BH never passes NaN** (`trials.py`).
   - NaN or a value outside [0, 1] never passes, is ranked last, and stays in m.
   - New tests:
     - `test_bh_never_passes_nan`: 07's table; expected `[F,T,T]`, `[T,F,T]`, `[F,F,T]`, `[T,T,F]`
     - `test_bh_does_not_depend_on_input_order`: every permutation of `[nan, .001, .02, .04, .3]`
     - `test_bh_passes_at_equality`: `[0.05]` passes at q = 0.05
6. **#6 An honest p-value** (`harness.py`).
   - p from a cluster-robust t on ISO-week totals with G − 1 df: ratio mean, SE = sqrt(G/(G−1)·Σ(T_g − mean·n_g)²)/N.
   - Below `MIN_WEEKS = 8`: p is NaN, `passes_bar` false, and the report says "too few weeks to judge".
   - Keep both bootstrap ranges in the report.
   - New tests:
     - `test_too_few_weeks_gives_no_p`
     - `test_one_sided_p_hand_value`: three-week hand case written out in the test, not imported
     - `test_null_rejection_rate_is_near_nominal`: seeded fair coins at 0.5, zero cost, 8 weeks, 1,000 seeds; rate ≤ 0.08
7. **#7 The count can't be dodged by accident** (`trials.py`, `holdout.py`, `harness.py`).
   - Anchor the defaults to `Path(__file__).resolve().parents[3] / "data" / "research"`.
   - `registry` and `sealed` become optional, defaulting to the anchored ones. When another path is used, the report and the trial line show it.
   - Hypothesis ids must match `^H[0-9]+(\.[a-z0-9_-]+)*$`.
   - `alpha` becomes the module constant `ALPHA = 0.05`, no longer a `run` argument, and is recorded.
   - New tests:
     - `test_bad_hypothesis_ids_are_refused` (`H4-a`, `h4.a`, `" H4.a"`, `""`, Cyrillic `Н4.a`)
     - `test_default_paths_do_not_depend_on_cwd`: `monkeypatch.chdir(tmp_path)`; compare the absolute paths and write nothing
     - `test_alpha_is_recorded`

**Important**

8. **#8** `registry.passes(trial_id)` uses the family's current count. The docs say a family's best is judged that way, and what a validation run is judged against. New test: `test_family_bar_uses_the_current_count`.
9. **#9** "Not informative" when the placebo's fills equal the real fills, not by a counter. The signal counter becomes private and counts signals returned; `signal_reads` becomes read-only. Docs: a losing placebo is not proof the signal is clean. New tests:
   - `test_noop_shuffle_is_not_informative`: same signal value on every market of a date
   - `test_signal_counter_cannot_be_faked`
10. **#10** `Dataset` refuses quotes outside (0, 1). A fill costing $1 or more is refused. New tests: `test_quotes_outside_0_1_are_refused`, `test_fill_costing_a_dollar_or_more_is_refused`.
11. **#11** Count bettable markets resolved at or before their own `decide_at` (`never_open`) in the report and headline. New test: `test_markets_resolved_before_their_decision_are_counted`.
12. **#12 and #13** (`holdout.py`).
    - An unlock note must be non-empty.
    - The access log is hash-chained, reusing the registry's helper.
    - Every trial records a hash of the split spec, and `run` refuses a family whose earlier trials used a different hash.
    - `SplitSpec` with no holdout is refused.
    - Add `embargo_days`: dates within that many days of a holdout date are `"embargo"`, neither train nor validation. Default 0, because the user decides the real value.
    - Add `SealedSplit.visible(dataset)`, which drops holdout and embargo dates. The docs say adapters must use it.
    - New tests:
      - `test_empty_unlock_note_is_refused`
      - `test_access_log_edits_are_detected`
      - `test_split_change_is_refused_by_run`
      - `test_split_without_holdout_is_refused`
      - `test_embargo_days_are_neither_train_nor_validation`
      - `test_visible_drops_holdout_rows`
13. **#14** Cross-platform lock around `verify` + `append`, using an OS lock that is released when the process dies: `fcntl.flock` on POSIX, `msvcrt.locking` on Windows, on a side file. Fix 1 is built around hard kills, so a leftover lock file must never block later appends. Parse errors become `RegistryError` with the line number. Add `registry.head()`. Fix the "by another tool" wording in `trials.py` and the docs. New tests:
    - `test_concurrent_appends_keep_the_chain`: 4 spawned processes × 10 appends; 40 lines, `verify()` passes
    - `test_half_written_line_raises_registry_error`
    - `test_head_is_the_last_line_hash`
    - `test_lock_is_released_when_a_writer_dies`: a spawned process takes the lock and calls `os._exit(1)`; the parent's append then succeeds
14. **#15 Tests for the surviving mutations.**
    - `test_no_fill_is_priced_at_one_minus_the_yes_mid` (N12; hand-built dataset, cost written out)
    - `test_fill_refuses_bad_side_and_missing_quote` (N8, N10)
    - `test_placebo_is_reproducible_across_runs` (N18)
    - `test_fingerprint_covers_every_table`: change one market, quote, signal and outcome in turn (N20)
    - `test_bar_counts_only_its_family` (N21)
    - `test_headline_and_report_agree` (N22; compute `placebo_informative` once)
    - `test_verify_rejects_a_line_without_prev` (N25)
    - `test_asking_up_to_exactly_t_is_fine` (N6)
    - N9 is covered by `test_bad_sizes_are_refused`. N15, N16, N17 and N35 are covered by fix 6's tests.
15. **#16** Each trial also records `alpha`, `placebo_seed`, `split_sha`, `max_quote_age`, `isolated`, `log_path`, and `source_sha` (sha256 of `inspect.getsource`, or None). New test: `test_trial_records_what_it_needs`.
16. **#17** `Dataset` refuses naive datetimes, duplicate market ids, more than one outcome per market, and rows for unknown markets. New tests: `test_dataset_refuses_naive_datetimes`, `test_dataset_refuses_duplicates`.
17. **#18** `open_markets()` without rescanning from the start (an index by `decide_at` and an open set). This is behaviour-preserving, so add no test. Report the timing at 2,000, 4,000 and 8,000 unique decision times in 08.
18. **#19, optional:** the minor items. No required tests.

`test_trials.py::test_the_only_public_writer_is_append` may be updated to the new public set. Say so in 08.

**Count.** 47 new tests, so the suite must end at **366 + 47 = 413 passed** under `uv run pytest`. If a fix genuinely needs a different test split, explain it in 08 and give the new total. Nothing may be skipped or xfailed.

## Mutation re-check (required)

For each fix, revert it on a scratch copy and show that its named test turns red. Include M0 (no change, all green) and MX (`raise ImportError` at the top of the copied `strategy.py`, which must error at collection; that is what proves the copy is imported). The runner Agent 1 used:

```python
# runner.py: python runner.py <copy-base-with-src-tests-pyproject> <repo>
import re, shutil, subprocess, sys; from pathlib import Path
from mutations import M  # list of (id, "research/<file>.py" or None, old, new)
BASE, REPO, WORK = Path(sys.argv[1]), sys.argv[2], Path(__file__).parent / "work"
for mid, f, old, new in M:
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
    print(mid, "|", out.stdout.strip().splitlines()[-1])
```

Run it from the session scratchpad, never inside the repo. Also rerun 07's 16 surviving mutations (N6, N8, N9, N10, N12, N15-N22, N25, N27, N35) and show each is now caught.

## Deliverable: `docs/handoff/08-implementation-summary.md`

Numbered to match 07's findings. For each:
- what changed
- the commits
- the test that proves it

Also include:
- the test count before (366) and after
- the mutation table: one revert per fix plus the 16 former survivors, with M0 and MX
- the #18 timings, and the full suite's run time before and after (spawn adds a process for each pass)
- anything skipped and why
- what still needs the user: the holdout shape (tail only, or interleaved weeks with `embargo_days`) before the first real `fix_split`, and the `max_quote_age` default
- that #4 (spawn) and #13 (lock) still need a run on the Windows PC; don't claim them done there

Commit 08 and push. Tell the user the final count and anything left open.

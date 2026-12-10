# 08: fixes for review 07 (research harness)

Agent 2, on the Mac, 2026-12-10. Built from `agent2-prompt.md` and `07-review-findings.md`. Start: `a207f8a`. Every fix is on `main`, one commit per fix, pushed.

**Count: 366 → 413 passed** under `uv run pytest` (47 new test functions, one per name in the prompt, no `parametrize`). Nothing skipped or xfailed. `tests/research` alone: 54 → 101.

Blind: nothing under `data/` was opened, no `pmscan` command was run, and no real data was used. Every run in this file is on `make_world` or a hand-built `Dataset`. Scratch work (the mutation runner, the timing script, a brute-force cross-check) lived in this session's scratchpad, with temp paths there.

## What changed, by finding

### 1. Every run is counted (critical)

- `TrialRegistry._start` writes a hash-chained start line before the strategy sees any data; it counts toward the family from then on. `_finish` writes the end: `done` with the numbers, or `raised: <ExceptionType>`. `run` catches `BaseException`, writes the raised line and re-raises, so `KeyboardInterrupt` is counted too. A hard kill leaves the start line, with status `started`.
- `count()`/`counts()` count started trials. `trials()` merges start and finish lines by `trial_id` (not by position, since other writers' lines can sit between them) into one dict per trial with a `status`. Trial ids are numbered by trials, not lines.
- `append` still writes one complete line (now with `"status": "done"` in it), so the old `test_trials.py` tests hold unchanged.
- `_start`/`_finish` are private: the only public writer is still `append`.
- Commit `fb176d9`. Tests: `test_raising_run_is_counted`, `test_interrupted_run_is_counted`. `test_reading_the_future_raises` (old line 86) now expects one trial with status `raised: LookaheadError`.

### 2. No fills at stale quotes (critical)

- `run(..., max_quote_age=timedelta(minutes=90))`. An order whose latest quote at `t` is older isn't filled; it's counted as `stale` in the report and the headline. The comparison is on `timedelta`s, so the 1µs boundary is exact.
- The report gives the median and max quote age of the fills. The trial records `max_quote_age` in seconds.
- Commit `7b899ef`. Tests: `test_stale_quotes_are_not_filled` (both of 07's strategies on `make_world(edge_sd=0)`: 0 bets, 790 stale = every order, no pass), `test_quote_age_boundary`.

### 3. Orders are copied at commit (critical)

- Only `type(o) is Order` is accepted. `market_id`, `side` and `size` are read once, checked (`market_id` and `side` must be plain `str`), and copied into `Fill` as plain values. `_settle` reads only the `Fill`.
- Size: a finite number above 0, not a bool. Ints are accepted and stored as float.
- Commit `43acfa9`. Tests: `test_only_order_instances_are_accepted`, `test_settlement_uses_the_committed_order`, `test_bad_sizes_are_refused`.

### 4. No state across passes or trials (critical)

- New module `passes.py`: `decide`, `fill`, `Fill`, `Pass`, and `run_passes`. By default each pass runs in a fresh interpreter (`multiprocessing.get_context("spawn")`, one `Process` per pass, both passes at once). The child gets only the visible data (or its shuffled copy), never the caller's `Dataset`, which also closes 07's stack-walk route to holdout rows. Results and exceptions come back over a pipe; a child's exception is re-raised in the parent with the child's traceback added as a note. If one pass fails, the other is terminated.
- `passes.py` imports only `strategy`, so a spawned pass starts fast. Test strategies moved to a new light module, `tests/research/research_strategies.py`, for the same reason. Without that move the research tests took 48s instead of about 12s at that point.
- The strategy is pickled before the start line is written. A closure or lambda gets a `TypeError` that says to define it at module level or pass `isolate=False`, and the trial never starts (it never ran). This is asserted inside `test_placebo_with_no_bets_is_flagged`, so the count stays at 47.
- `isolate=False` runs both passes in process, each with a deep copy. The report row says `isolated: false`, and the trial records `isolated`.
- In both modes the placebo is flagged (`placebo_problem`) when it has no bets while the real pass has some, or when the strategy was handed no signals but the placebo's fills differ from the real ones. **Choice:** a flagged placebo also makes `passes_bar` false, and `registry.passes` agrees. That's stricter than "flag".
- If a fresh interpreter can't start (code piped into `python`, where spawn can't re-import `__main__`), the error now says what to do instead of a bare `BrokenPipeError` (`898971e`).
- Existing tests given `isolate=False`, as the prompt allowed: `peeker`, `cheat`, `looker`, `historian`, `strat`, `stale`, `cheap_yes`, `spy`.
- Commit `21abd10`. Tests, in a new file `tests/research/test_isolation.py`: `test_class_level_state_does_not_reach_the_placebo`, `test_module_cache_does_not_carry_to_the_next_trial`, `test_placebo_with_no_bets_is_flagged` (in process), `test_instance_state_starts_fresh_each_pass` (runs both modes; the in-process one is what catches a missing deep copy, N19).

### 5. BH never passes NaN (critical)

- NaN, non-numbers and values outside [0, 1] never pass, sort last (ties broken by input position), and stay in m.
- Commit `f154710`. Tests: `test_bh_never_passes_nan` (07's four rows, plus out-of-range values), `test_bh_does_not_depend_on_input_order` (all 120 permutations of `[nan, .001, .02, .04, .3]`), `test_bh_passes_at_equality`.

### 6. An honest p-value (critical)

- `one_sided_p(bets)`: cluster-robust t on ISO-week totals (the same `week_of` the block bootstrap uses), ratio mean, SE = sqrt(G/(G−1)·Σ(T_g − mean·n_g)²)/N, one-sided tail of t with G − 1 df. NaN with fewer than 2 weeks or zero SE.
- `MIN_WEEKS = 8` is applied in `run`, not in the function, so the hand test can use 3 weeks. Below 8 weeks the p-value is NaN, `passes_bar` is false, and the report says "n/a: too few weeks to judge (6 of the 8 needed)". The report and headline carry `n_weeks`. Both bootstrap ranges stay.
- Null check: fair coins, 8 ISO weeks, 1,000 seeds: rejection rate at p ≤ 0.05 is **0.058**, which matches 07's 0.059.
- Consequence: the test world's validation split (06-20 to 07-19, 5 weeks) can never give a p-value. On real data the validation and holdout periods each need 8 weeks with bets to be judged at all. See "Needs the user".
- Commit `e7b6efa`. Tests: `test_too_few_weeks_gives_no_p`, `test_one_sided_p_hand_value` (three weeks written out; t = 1.6461098; with 2 df the tail has a closed form, (1 − t/√(t²+2))/2 = 0.1207433; every bet on its own date, so date or bet clustering would differ; also identical weeks, one week and no bets give NaN), `test_null_rejection_rate_is_near_nominal` (checks 0.02 ≤ rate ≤ 0.08).

### 7. The count can't be dodged by accident (critical)

- `RESEARCH_DIR = Path(__file__).resolve().parents[3] / "data" / "research"`. `DEFAULT_PATH`, `DEFAULT_SPLIT`, `DEFAULT_UNLOCK` and `DEFAULT_ACCESS_LOG` hang off it, so they're absolute.
- `run(..., sealed=None, registry=None)`: the defaults are built inside `run`, not as default arguments, because building `SealedSplit()` reads `split.json`. Each trial records `log_path` and `split_path`. When either isn't the repo's, the report adds a row saying so and that the trial isn't in the real count.
- Hypothesis ids must `fullmatch` `H[0-9]+(\.[a-z0-9_-]+)*`. `fullmatch` because `$` with `re.match` lets a trailing newline through. `family_of` raises `ValueError`, and so does every registry write and `run` (before anything is logged).
- `ALPHA = 0.05` in `trials.py`. `alpha` is no longer a `run` argument (passing it is a `TypeError`), and it's recorded in each trial.
- Commit `3593910`. Tests: `test_bad_hypothesis_ids_are_refused` (the five from the prompt plus `"H4.a\n"`, `"H4 .a"`, `"H4.A"`), `test_default_paths_do_not_depend_on_cwd` (compares the constants and `TrialRegistry().path`; never builds a default `SealedSplit`, writes nothing), `test_alpha_is_recorded`.

### 8. The family bar uses the current count (important)

- `registry.passes(trial_id)`: the trial's p against Bonferroni at `ALPHA` over every trial its family has started so far, later ones included. It's false for a trial that didn't finish, has no p, or whose placebo was flagged. The docs say a family's best is judged this way, and that a validation run is judged against every trial in its family, train included (conservative).
- Commit `7529ebf`. Test: `test_family_bar_uses_the_current_count`.

### 9. Placebo blind spots (important)

- "Not informative" now means the placebo's fills equal the real fills. It's computed once and used by both the headline and the report.
- `View.signal_reads` is a read-only property over a private (name-mangled) counter of Signal records handed out, not calls. Asking for a signal that isn't there counts nothing.
- The docs say a losing placebo is not proof the signal is clean (a leak carried in a signal looks like an edge), and that date-only grouping mixes cities.
- Zero placebo bets is flagged (fix 4).
- **Not done** (07 listed them as options): a placebo group per market, and a 20-seed permutation p.
- Commit `f1bfba8`. Tests: `test_noop_shuffle_is_not_informative`, `test_signal_counter_cannot_be_faked`.

### 10. Price and size bounds (important)

- `Dataset` refuses a quote whose mid isn't strictly between 0 and 1 (NaN included).
- A fill whose cost per share (mid + added + fee) is $1 or more raises `OrderError`.
- Sizes: fix 3.
- Commit `de45a92`. Tests: `test_quotes_outside_0_1_are_refused`, `test_fill_costing_a_dollar_or_more_is_refused` (0.98 + 2c is exactly $1.00 and is refused; 0.97 fills).

### 11. Markets resolved before their decision (important)

- `never_open`: bettable markets whose outcome is at or before their own `decide_at`. It's in the report ("markets never offered") and the headline.
- Commit `43b4291`. Test: `test_markets_resolved_before_their_decision_are_counted` (one before, one exactly at).

### 12 and 13. Holdout seal and embargo (important)

- The hash chain is now a small `_Chain` class in `trials.py`, shared by the trial log and the holdout access log (which raises `HoldoutError`).
- **Unlock note:** an empty or whitespace-only unlock file is refused and logged as `refused: empty unlock note`.
- **Access log:** chained, and checked on every `access_log()` and `holdout_days()` call. Removing or editing an earlier access is detected. Deleting the whole file isn't; that's documented.
- **Split hash:** `SealedSplit.split_sha` (a property, so 07's "every public callable" test doesn't call it) is the sha256 of the spec's canonical JSON, not of the file's bytes, which differ in line endings. Every trial records it.
  - The registry refuses, inside its lock, a trial whose family has an earlier trial with a different `split_sha`.
  - **Choice:** an earlier trial without a `split_sha` (a pre-fix log, or a hand `append`) isn't compared, so an old log doesn't lock a family forever.
- **Required holdout:** `SplitSpec` with no holdout raises.
- **Embargo:** `SplitSpec.embargo_days` (default 0). Dates within that many days of a holdout date are `"embargo"`: not train, validation or holdout. It's stored in `split.json`; an old file without the key reads as 0.
- **`visible`:** `SealedSplit.visible(x)` takes a `Dataset` (returns it cut to train and validation dates) or dates (returns the visible ones). It accepts dates so that 07's `test_search_api_never_returns_a_holdout_day`, which calls every public method with a list of dates, covers it automatically. The docs say adapters must load through it.
- **Not done:** nothing stops a strategy from creating the unlock file; it's documented as the user's to watch.
- Commit `9b040e1`. Tests: `test_empty_unlock_note_is_refused`, `test_access_log_edits_are_detected` (deletes the middle, allowed line, the one that would make the next use a flagged reuse), `test_split_change_is_refused_by_run`, `test_split_without_holdout_is_refused`, `test_embargo_days_are_neither_train_nor_validation`, `test_visible_drops_holdout_rows`.

### 14. Trial log robustness (important)

- **Lock:** `_Chain.locked()` holds an OS lock on a side file `<log>.lock`: `fcntl.flock` on POSIX, `msvcrt.locking` (1 byte at offset 0) on Windows.
  - It tries without blocking and retries every 5ms for up to `LOCK_TIMEOUT = 30s`, then raises `RegistryError`, so a regression fails instead of hanging.
  - The OS drops the lock when the process dies. The side file is never deleted, and its presence blocks nothing.
  - Readers take the lock too, so a reader never sees a half-written line from a live writer.
  - `git_state` runs inside the lock, between the read and the write, as before.
- **Parse errors:** a line that isn't whole JSON (or a file that isn't UTF-8) raises `RegistryError` naming the line. `trials()` now checks the chain too, so `count()` and `passes()` refuse an edited log. That's stricter than before.
- **`head()`:** `registry.head()` gives the last line's hash.
- **Wording:** the `trials.py` docstring and the docs now say a tool that recomputes the hashes passes `verify()`, and that anchoring `head()` elsewhere is what makes rewrites and tail deletions visible.
- Commit `a82df33`. Tests: `test_concurrent_appends_keep_the_chain` (4 spawned writers × 10, started together on a barrier), `test_half_written_line_raises_registry_error`, `test_head_is_the_last_line_hash`, `test_lock_is_released_when_a_writer_dies` (the child takes the lock; the parent confirms it's held; the child `os._exit(1)`s; the side file is still there; the parent's append succeeds).

### 15. Tests for the surviving mutations (important)

- Commit `9443bb4`. Tests:
  - `test_no_fill_is_priced_at_one_minus_the_yes_mid` (N12; Yes mid 0.30, No mid 0.70, cost 0.722016 written out)
  - `test_fill_refuses_bad_side_and_missing_quote` (N8, N10)
  - `test_placebo_is_reproducible_across_runs` (N18)
  - `test_fingerprint_covers_every_table` (N20)
  - `test_bar_counts_only_its_family` (N21)
  - `test_headline_and_report_agree` (N22)
  - `test_verify_rejects_a_line_without_prev` (N25; a one-line log, where the old `rec.get("prev", "")` would pass)
  - `test_asking_up_to_exactly_t_is_fine` (N6)
- N9 is covered by `test_bad_sizes_are_refused`; N15, N16, N17 and N35 by fix 6's tests; N19 by `test_instance_state_starts_fresh_each_pass`; N27 by `test_bh_passes_at_equality`.

### 16. The trial line records what it needs (important)

- Each trial now also records:
  - `alpha` (`3593910`)
  - `placebo_seed` (`6376ad1`)
  - `split_sha` (`9b040e1`) and `split_path` (`3593910`)
  - `max_quote_age` in seconds (`7b899ef`)
  - `isolated` (`21abd10`)
  - `log_path` (`3593910`)
  - `source_sha` (`6376ad1`): the sha256 of `inspect.getsource` of the strategy's function, or of its class for an instance; None when there's no source, e.g. a `functools.partial`.
- Test: `test_trial_records_what_it_needs`.

### 17. `Dataset` input checks (important)

- `Dataset` refuses:
  - datetimes without a time zone, in markets, quotes, signals and outcomes (any zone is fine)
  - repeated market ids
  - more than one outcome per market
  - quotes, signals or outcomes for a market that isn't in the data
- Commit `a702ed6`. Tests: `test_dataset_refuses_naive_datetimes`, `test_dataset_refuses_duplicates` (repeated ids and outcomes, plus the three unknown-market cases).

### 18. `open_markets()` without rescanning (important)

- Each `Dataset` keeps an `_OpenMarkets` index: markets sorted by `decide_at` and outcomes sorted by `resolved_at`, with an open set updated as `t` moves forward. An earlier `t` starts over. Order and the bettable filter are unchanged.
- Behaviour-preserving, so no test was added. As an extra check, a scratch script compared it with a brute-force definition on 200 random worlds: 12,714 comparisons, with `t` in order, shuffled, and 1µs after each time, plus a `make_world` slice. All agreed.
- Commit `04ddfe9`. Timings are below.

### 19. Minor

- **Report bug:** "n/a (no bets)" printed when the 10c curve point was exactly 0.0. Fixed (`last is not None`); it went in with the p-value commit `e7b6efa`.
- **Duplicate computation:** the headline and the report computed `placebo_informative` separately. It's now computed once (`f1bfba8`).
- **Direct calls:** the docs and the `passes.py` docstring say results from calling `decide`, `_settle` or `cost_curve` directly don't count (`5174ab6`).
- **Per-dollar profit:** the report adds profit per dollar staked, and the headline records `staked` (`898971e`).
- **Repeated reads:** `verify()` and `append` now read the file once, under the lock (`a82df33`).

### Docs

- `docs/research-harness.md` is rewritten for all of the above (`5174ab6`, `afa1683`): how to write a strategy that pickles, `isolate`, stale quotes, the p-value and `MIN_WEEKS`, the start/finish lines, `head()`, the lock, `passes()`, embargo and `visible()`, the placebo's limits, and the decisions left to the user.
- `e30c434` wraps long lines.

## Test changes to existing files

- `test_harness.py`: the old line 86 was flipped (fix 1), and `isolate=False` was added to the eight nested strategies (fix 4). Nothing else in the existing tests changed.
- `test_trials.py::test_the_only_public_writer_is_append` (as the prompt allowed) now expects the public set `{"append", "trials", "counts", "count", "verify", "passes", "head"}`. `append` is still the only public writer: the harness's `_start` and `_finish` are private.
- No test was deleted, skipped or xfailed.

## Mutation re-check

Runner: Agent 1's, run from the scratchpad on a fresh copy of `src`, `tests` and `pyproject.toml` taken at `e30c434`. It asserts each pattern occurs exactly once and the file changed, then runs `tests/research` (101 tests) with `-c <copy>/pyproject.toml --rootdir <copy> -p no:cacheprovider` and a pre-created `--basetemp`. Two extensions:

- A mutation may list several edits. A revert sometimes needs two sites (for example "settle reads the live order" adds a class and changes the return).
- The list can be split into slices to run in parallel.

Spawned children inherit the parent's `sys.path`, so they import the copy. MX proves the copy is imported. R2, R3b, R10b, N8, N10 and N12 only change code that runs in the spawned child, and all turn red, so the children use the copy too.

**Result: every revert turns its named test red; all 16 former survivors are now caught; R17 (behaviour-preserving) stays green, as it should.** 58 runs: M0, MX, 37 reverts, 19 survivor rows (N17, N21 and N22 have two variants each).

R-ids follow the prompt's fix numbers, which differ from 07's finding numbers after 12. R1-R12 are 07's #1-#13 (R12 covers #12 and #13), R13 is #14 (the trial log lock), R15 is #16, R16 is #17 and R17 is #18. The N rows are 07's #15 (the prompt's fix 14).

| id | mutation | result | caught by |
|---|---|---|---|
| M0 | none (control) | 101 passed | |
| MX | `raise ImportError` at the top of the copied `strategy.py` | 5 collection errors | proves the copy is imported |
| R1a | a raised run gets no finish line | 4 failed | `test_raising_run_is_counted`, `test_interrupted_run_is_counted`, `test_reading_the_future_raises`, `test_only_order_instances_are_accepted` |
| R1b | count only finished trials | 34 failed | both fix 1 tests, and 32 more: a running trial's own count becomes 0, so no bar can be built |
| R1c | raised trials don't count (closest to the old behaviour) | 2 failed | `test_raising_run_is_counted`, `test_interrupted_run_is_counted` |
| R2 | fill at any quote age | 2 failed | `test_stale_quotes_are_not_filled`, `test_quote_age_boundary` |
| R3a | accept any order-like object | 1 failed | `test_only_order_instances_are_accepted` |
| R3b | settlement reads the live order again (two edits: a lazy fill class) | 1 failed | `test_settlement_uses_the_committed_order` |
| R3c | old size check (`size > 0` only) | 1 failed | `test_bad_sizes_are_refused` |
| R4a | both passes in process by default | 4 failed | `test_class_level_state_does_not_reach_the_placebo`, `test_module_cache_does_not_carry_to_the_next_trial`, `test_placebo_with_no_bets_is_flagged`, `test_trial_records_what_it_needs` |
| R4b | no flag for a placebo with no bets | 1 failed | `test_placebo_with_no_bets_is_flagged` |
| R5 | BH sorts by raw p and passes NaN (two edits) | 2 failed | `test_bh_never_passes_nan`, `test_bh_does_not_depend_on_input_order` |
| R6 | p from the week range by normal approx., no minimum (two edits) | 2 failed | `test_too_few_weeks_gives_no_p`, `test_instance_state_starts_fresh_each_pass` |
| R7a | relative default paths | 1 failed | `test_default_paths_do_not_depend_on_cwd` |
| R7b | any hypothesis id | 1 failed | `test_bad_hypothesis_ids_are_refused` |
| R7c | `re.match` instead of `fullmatch` | 1 failed | `test_bad_hypothesis_ids_are_refused` |
| R7d | `alpha` is a `run` argument again | 1 failed | `test_alpha_is_recorded` |
| R8 | `passes()` uses the count when the trial ran | 1 failed | `test_family_bar_uses_the_current_count` |
| R9a | informative = read any signal | 1 failed | `test_noop_shuffle_is_not_informative` |
| R9b | the counter counts calls | 1 failed | `test_signal_counter_cannot_be_faked` |
| R10a | quotes at or outside 0 and 1 accepted | 1 failed | `test_quotes_outside_0_1_are_refused` |
| R10b | fills at $1 or more accepted | 1 failed | `test_fill_costing_a_dollar_or_more_is_refused` |
| R11 | `never_open` not counted | 1 failed | `test_markets_resolved_before_their_decision_are_counted` |
| R12a | empty unlock note accepted (two edits) | 1 failed | `test_empty_unlock_note_is_refused` |
| R12b | access log not checked (two edits) | 1 failed | `test_access_log_edits_are_detected` |
| R12c | split change not refused | 1 failed | `test_split_change_is_refused_by_run` |
| R12d | split without a holdout accepted | 1 failed | `test_split_without_holdout_is_refused` |
| R12e | embargo ignored | 2 failed | `test_embargo_days_are_neither_train_nor_validation`, `test_visible_drops_holdout_rows` |
| R12f | `visible()` keeps holdout dates | 2 failed | `test_visible_drops_holdout_rows`, `test_search_api_never_returns_a_holdout_day` |
| R13a | no lock (the `flock` call replaced by `pass`) | 2 failed, in 4 of 4 runs | `test_concurrent_appends_keep_the_chain`, `test_lock_is_released_when_a_writer_dies` |
| R13b | a plain lock file (`O_EXCL`) that outlives its writer (two edits) | 1 failed (after the 30s lock timeout) | `test_lock_is_released_when_a_writer_dies` |
| R13c | a cut-off line gives a raw `JSONDecodeError` | 1 failed | `test_half_written_line_raises_registry_error` |
| R13d | `head()` hashes the first line | 1 failed | `test_head_is_the_last_line_hash` |
| R15a | no placebo seed in the trial | 1 failed | `test_trial_records_what_it_needs` |
| R15b | no source hash in the trial | 1 failed | `test_trial_records_what_it_needs` |
| R16a | naive datetimes accepted | 1 failed | `test_dataset_refuses_naive_datetimes` |
| R16b | repeated market ids accepted | 1 failed | `test_dataset_refuses_duplicates` |
| R16c | repeated outcomes accepted | 1 failed | `test_dataset_refuses_duplicates` |
| R17 | `open_markets()` rescans from the start (the old code) | 101 passed | behaviour-preserving: green is the expected result |
| N6 | `_until`: `>` to `>=` | 1 failed | `test_asking_up_to_exactly_t_is_fine` |
| N8 | side check removed | 1 failed | `test_fill_refuses_bad_side_and_missing_quote` |
| N9 | size check removed | 1 failed | `test_bad_sizes_are_refused` |
| N10 | no-quote check removed, fill at 0.5 (two edits) | 1 failed | `test_fill_refuses_bad_side_and_missing_quote` |
| N12 | No side priced at the Yes mid | 1 failed | `test_no_fill_is_priced_at_one_minus_the_yes_mid` |
| N15 | p clusters per bet instead of per week | 1 failed | `test_one_sided_p_hand_value` |
| N16 | p clusters per date | 1 failed | `test_one_sided_p_hand_value` |
| N17a | G/(G−1) factor dropped | 1 failed | `test_one_sided_p_hand_value` |
| N17b | normal tail instead of t with G − 1 df | 2 failed | `test_one_sided_p_hand_value`, `test_null_rejection_rate_is_near_nominal` |
| N18 | placebo seed random per run | 1 failed | `test_placebo_is_reproducible_across_runs` |
| N19 | deep copy removed (in-process mode) | 1 failed | `test_instance_state_starts_fresh_each_pass` |
| N20 | fingerprint ignores signals | 1 failed | `test_fingerprint_covers_every_table` |
| N21a | `run`'s bar counts every family | 1 failed | `test_bar_counts_only_its_family` |
| N21b | `passes()` counts every family | 1 failed | `test_family_bar_uses_the_current_count` |
| N22a | headline `placebo_informative` always true | 3 failed | `test_headline_and_report_agree`, `test_noop_shuffle_is_not_informative`, `test_price_only_strategy_gets_an_identical_placebo` |
| N22b | report `placebo_informative` always true | 3 failed | same three |
| N25 | `verify` accepts a line without `prev` | 1 failed | `test_verify_rejects_a_line_without_prev` |
| N27 | BH `<=` to `<` | 1 failed | `test_bh_passes_at_equality` |
| N35 | zero-SE guard removed | 1 failed | `test_one_sided_p_hand_value` |

The old N15, N16, N17 and N35 targeted the normal-approximation `one_sided_p`, which no longer exists, so they're rewritten against the new p code: per-bet clusters, per-date clusters, the G/(G−1) factor or the df, and the zero-SE guard. Each research run took 25-30s (R13b 58s, the lock timeout), three slices in parallel.

## Timings

**#18**, one decision time per market (markets 10 minutes apart, each resolving 2 days later, one quote 30 minutes before the decision), `run` end to end with a strategy that calls `open_markets()` once per decision:

| decision times | before, in process | after, in process | before, isolated | after, isolated |
|---|---|---|---|---|
| 2,000 | 0.85s | 0.32s | 2.32s | 2.04s |
| 4,000 | 3.04s | 0.58s | 4.35s | 2.32s |
| 8,000 | 11.88s | 1.17s | 10.71s | 2.82s |

"Before" is the code just before `04ddfe9`. In process it matches 07's 0.8 / 2.9 / 11.4s. "Isolated" includes about 1.5s of spawn and import overhead per run (both passes start at once).

**Suite**, on the Mac:

| | before (`a207f8a`) | after |
|---|---|---|
| `uv run pytest` | 366 passed in 25.1s | 413 passed in 44.4s |
| `tests/research` | 54 passed in 7.4s | 101 passed in 24.7s |

Spawn adds two processes per `run`, started together. Moving the test strategies into a small module that doesn't import the harness keeps each child's start-up to roughly 0.2s of imports.

## Skipped, and why

- **07 #9 options:** a placebo group per market, and a 20-seed permutation p. Optional in 07, not in the prompt's list.
- **07 #12:** a strategy can still create `UNLOCK_HOLDOUT`, and deleting the whole access log isn't detectable. Documented; there's no code-level fix that a process with file access can't get around.
- **07 #14:** a log rewritten with recomputed hashes still passes `verify()`. As 07 said, only an outside anchor (`head()` written into a commit) catches it.
- **`ROADMAP.md`:** not updated, because the prompt forbids it, although `AGENTS.md` asks for it. Someone should add this session's row: fixes for 07 done, 413 tests, Windows run of #4 and #13 pending.
- One commit in this range isn't mine: `a0ac9a8` (a roadmap edit made in the same working tree while I worked).

## Needs the user

1. **The holdout shape**, before the first real `fix_split`:
   - **tail only:** one block at the end
   - **interleaved weeks with `embargo_days`:** each holdout week also costs `2 × embargo_days` days of neighbours

   Either way, with `MIN_WEEKS = 8` the validation period and the holdout each need at least 8 ISO weeks with bets before they can be judged at all.
2. **`max_quote_age`:** the 90-minute default is a placeholder. Set it once real price history shows the gaps.
3. **Windows (not claimed done there):**
   - #4 (spawn) and #14 (the `msvcrt.locking` branch) have only run on macOS; the Windows lock code has never executed.
   - Run `uv run pytest` on the PC, especially `tests/research/test_isolation.py` and the four lock tests in `test_trials.py`.
   - On Windows `uv run` starts Python through a launcher `.exe`; spawn should cope, but that's unverified.
4. **Notebooks:** a strategy defined in a notebook cell can't be sent to a fresh interpreter. Put strategies in a `.py` module, or use `isolate=False`, which every report and trial line marks.

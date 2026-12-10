# Summary 06: research docs and the research-harness skeleton

Date: 2026-12-09. Built on the PC (Windows), in the worktree `../polymarket-scanner-research-harness`, on branch `research-harness-work` (off `bc82691`). Implements `docs/handoff/research-harness-prompt.md`.

**Still blind.** Everything ran on synthetic data and the existing fixtures. Nothing under `data/` was read or written, including the main checkout's. No network calls, downloads, scans or backtests. Frozen and owned files are untouched: the branch only adds files (`git diff --name-status bc82691..HEAD` shows only `A` lines, no `M`).

**Suite.** Baseline in the fresh worktree, before any change: **312 passed on Windows**. That is the first green run on the PC, the check `ROADMAP.md` Phase 2 is waiting for, but in the worktree, not the main checkout. With this branch: **366 passed** (312 + 54 new), offline.

## Commits

| commit | what |
|---|---|
| `b58a1db` | `docs/hypotheses.md`: H1-H6, the stop rule, kill criteria for H2-H6 marked "proposed, needs the user's approval" |
| `6af5f8e` | `docs/paper-test-design.md`: freeze first, power calculation with the F11 numbers, per-pick log, CLV, kill criteria, no peeking, the step to real money, what paper can't show |
| `afdf23c` | `research/trials.py`: append-only JSONL trial log with a hash chain, family counts, Bonferroni bar, Benjamini-Hochberg |
| `5814d3e` | `research/holdout.py`: split fixed once, `train_days`/`validation_days`, `holdout_days` behind the unlock file, access log, reuse flagged |
| `91e5ab2` | `research/strategy.py`: `View` that raises `LookaheadError` past `t`, `Order`, `Costs` (weather `cost_per_share`), `Dataset` |
| `df8b207` | `research/harness.py` + `synthetic.py`: `run()` with costs, settle after commit, date/week bootstrap (weather's), placebo, cost curve, automatic trial; synthetic world and example strategies |
| `f598d34` | Sentinel test fix found by the mutation check (H3 below) |
| `5a4cf2e` | `docs/research-harness.md` |
| `d1da360` | Trial log docstring says what the hash chain can't see (the newest lines); commit taken from the package's repo |
| `14f4817` | Orders on markets that never resolve are counted as `unsettled`, not dropped |
| last two | this summary, then the doc fixes from the final review |

## Mutation check

Script in the session scratchpad (not the repo). It copies `src/`, `tests/` and `pyproject.toml` to a scratch folder, makes one edit, and runs `tests/research` with the worktree's Python. A probe confirmed the copy's `pmscan.research` was the one imported.

| mutation | result | caught by |
|---|---|---|
| M0 none | 54 passed | (canary) |
| MX import broken | 2 collection errors | (canary) |
| L1 `LookaheadError` check removed | 4 failed | `test_asking_past_t_raises` ×3, `test_reading_the_future_raises` |
| L2 outcome readable before it resolves | 3 failed | `test_open_outcome_raises`, `test_data_one_tick_after_t_is_not`, `test_reading_an_outcome_before_commit_raises` |
| H1 holdout guard removed (no unlock needed) | 2 failed | `test_holdout_needs_the_unlock_file`, `test_every_access_is_logged` |
| H2 `train_days` also returns holdout days | 8 failed | both sentinel tests, `test_search_api_never_returns_a_holdout_day`, others |
| H3 harness ignores the split (`visible = data`) | 2 failed | `test_no_holdout_row_reaches_a_strategy[train/validation]` |
| T1 trial logging skipped | 4 failed | `test_same_strategy_twice_logs_two_trials`, `test_trial_records_split_and_costs`, `test_cost_curve_reprices_the_same_picks`, `test_orders_on_markets_that_never_resolve_are_counted` |
| C1 cost term dropped (cost = mid) | 4 failed | `test_every_bet_pays_the_cost`, `test_no_edge_loses_about_its_costs`, placebo, curve |
| C2 added cost dropped, fee kept | 4 failed | same as C1 |
| P1 placebo not shuffling | 2 failed | `test_placebo_of_planted_edge_loses`, `test_shuffle_moves_signal_values_within_date_only` |
| P2 placebo shuffles across all dates | 1 failed | `test_shuffle_moves_signal_values_within_date_only` |

The first run missed **H3**. The holdout was at the end of the sample, so the time gate hid it even when the harness ignored the split. The sentinel test now uses interleaved holdout weeks (every 4th week plus the tail), so only the split can keep them out (`f598d34`). After that, every mutation is caught.

## Decisions and why

- **The placebo shuffles signals within date, not outcomes.** With a fixed stake, shuffling outcomes makes every market win at about the date's average rate. Buying Yes on every market at 20-80c (2c added plus the fee) would then show about +9% per dollar staked, from nothing. The weather placebo shuffles forecasts for the same reason. Consequences:
  - Outside information has to arrive as a `Signal`.
  - A price-only strategy gets an identical placebo, marked "not informative" in the report. There is a test for this.
- **Data stamped exactly at `t` is known at `t`**, for quotes, signals and outcomes alike. Tested on both sides of the boundary.
- **The cost curve re-prices the same picks**, unlike the weather curve, which redoes them. A generic strategy's picks may depend on cost in ways the harness can't replay cheaply.
- **The trial log is append-only by API, and edits to earlier lines are detected by a hash chain.** Editing, deleting or reordering earlier lines makes the next `append` refuse. **Limit:** a change to the newest lines, or deleting them, can't be seen from the file alone. A test pins this. Keeping a copy of the log elsewhere, or committing its last hash, would cover it. Nothing is built for that.
- **Unsettled orders are counted, not dropped.** Orders on markets with no outcome (voided markets in real data) show up as `unsettled` in the report and trial headline (the F5 lesson).
- **The commit recorded is the package's own repo** (`git_state` runs in `src/pmscan/research/`), not whatever folder the script was started from. Trials count per family: the hypothesis id up to the first dot.
- **A second holdout use is allowed but flagged** (warning plus a `flag` in the access log), as the prompt said. The unlock file's text is copied into the log.
- **No `run` on the holdout.** The registry refuses `split="holdout"`, and the one final test should be designed with the user when there's a candidate.
- **Validation runs see train dates as history** but bet only on validation dates.
- **Strategies are deep-copied** before the real and the placebo pass, so object state doesn't carry over. State kept in a closure is shared between the passes; this is documented.
- **The p-value is a normal approximation** from the week-block range. It's rough, but it lets the trial count set the bar without changing the weather code.
- **`synthetic.py` is in the package**, not in tests, so the docs example and later sanity checks can use it.

## Skipped or not done

- No `gwt land`. Another session may be using the main checkout on this PC.
- Nothing in `data/`, no adapters, no CLI wiring, as the prompt said.
- `ROADMAP.md` and `AGENTS.md` are untouched (see below).

## For the user

**Landing.** The branch is pushed and ready. Once the PC prep session is done and the main checkout is clean, run `gwt land research-harness`, or from a clean main checkout: `git merge --no-ff research-harness-work`, then push.

**Decide next:**
1. Approve or change the proposed kill criteria for H2-H6 (`docs/hypotheses.md`).
2. If H4 (the calibration study) is next: fix its split with `fix_split` before any data is looked at, and decide decision times per market type. Then a first adapter for historical resolved markets, which needs a network that reaches Polymarket (`docs/research-harness.md`, "Next step").
3. For paper trading, whenever it comes: the logger fields that `pmscan check` doesn't record yet (`docs/paper-test-design.md` section 3). That would be a named v2 of the logger.

**Roadmap lines that should change** (for whoever updates `ROADMAP.md`):
- Side tracks, Hypothesis backlog: "(`docs/hypotheses.md`, not written yet)" → written. H1-H6 are listed, with kill criteria for H2-H6 waiting on approval.
- Side tracks, Research funnel: "Research harness" → `[x]` skeleton (synthetic data only). "Automatic trial log" → `[x]`. "Sealed holdout" → `[x]` (code; no split fixed for real data yet). The calibration study stays `[ ]`.
- Phase 4, "Design doc" → `[x]` `docs/paper-test-design.md`.
- Phase 2, "`uv run pytest` green on the PC": 312 passed on Windows in this worktree at `bc82691`. The prep session's run in the main checkout is the one to record. This one is supporting evidence.
- Progress log row: "2026-12-09 | PC | Research docs (hypotheses, paper test design) and research-harness skeleton on branch `research-harness-work`, 366 tests, mutation check all caught; not landed yet."
- Decision log rows: "placebo shuffles signals, not outcomes (outcome shuffle makes cheap buys look profitable)"; "trial log append-only with a hash chain; holdout behind a hand-made unlock file".

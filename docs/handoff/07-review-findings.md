# Review 07: independent check of the research harness

**Verdict: Fix first.** The time gate on the `View` methods is correct at the `t` boundary on both sides. The split keeps holdout rows away from a strategy, and the cost formula matches a hand recomputation. All 12 of the builder's mutations are caught. But a strategy or a search loop can still get an answer it shouldn't, in seven ways. Each one was shown through `run()` on synthetic data, and each ends in a false `passes_bar`, a trial that isn't counted, or a wrong number:

- a run that raises isn't logged
- fills at stale quotes
- order objects read again at settlement
- state that `deepcopy` doesn't reset
- NaN passing Benjamini-Hochberg
- an anti-conservative p-value with few weeks
- trial counts that depend on the working directory and on the caller

None of these touch the weather code.

Date: 2026-12-10. Reviewer: Agent 1, on the Mac. HEAD at review time: `d121526`. The research code is unchanged since the merge (`git diff 7283552 HEAD -- src tests` is empty).

## What I did and didn't do

- **Read**: `AGENTS.md`, `docs/handoff/agents.md`, `06-research-harness-summary.md`, `docs/research-harness.md`, the 01 and 04 reviews, all of `src/pmscan/research/`, all of `tests/research/`, the reused weather functions (`rule.cost_per_share`, `rule.settle`, `summary.bootstrap_range`, `summary.block_bootstrap_range`, `diagnostics.break_even`), `docs/hypotheses.md` and `docs/paper-test-design.md`.
- **Suite**: `uv run pytest` gives **366 passed** (25.4s). `tests/research` alone gives **54 passed**.
- **Blind**: I didn't open `data/` or run `backtest`, `check`, `scan`, `score` or `datacheck`, and I made no network calls. One setup command contained an `ls` of `data/` with its output sent to `/dev/null`; nothing was shown or read. Two plain-text edits (one probe script in the scratchpad, one line of `agent2-prompt.md`) were done with bare `python3` instead of `uv run`; they ran no project code. Every number below comes from synthetic worlds (`make_world` or hand-built `Dataset`s). Probe results are given as pass/fail, counts and p-values, not profit figures.
- **Scratch**: I used this session's scratchpad, `/private/tmp/claude-501/s/172619550635/scratchpad`, not the path named in the prompt, which belongs to another session.
  - Probes ran from inside it with explicit temp paths, so no default `data/research/...` path could land in the repo.
  - Each probe asserted that `pmscan.research.__file__` was the scratch copy before running.
- **Mutation runner**: it copies `src/`, `tests/` and `pyproject.toml` fresh for every mutation, asserts the pattern occurs exactly once and that the file changed, and runs `tests/research` with `-c <copy>/pyproject.toml --rootdir <copy> -p no:cacheprovider` and a pre-created `--basetemp`.
  - M0 (no change) is green.
  - MX (an `ImportError` at the top of the copied `strategy.py`) errors at collection, so the copy is the code under test.
  - The runner is reproduced in `agent2-prompt.md`.

Severity:
- **critical**: a strategy or search loop can get an answer it shouldn't, or a number is wrong
- **important**: weakens a guard or a test
- **minor**: hygiene

## Ranked findings

| # | severity | finding |
|---|---|---|
| 1 | critical | A run that raises or is interrupted logs no trial; a strategy can drop its own losing runs |
| 2 | critical | Fills at any quote, however old: a no-edge world passes the bar and the placebo looks like a clean pass |
| 3 | critical | The harness keeps the strategy's order object and reads side, size and id again at settlement |
| 4 | critical | State outside the instance (class attributes, module globals, closures) carries across passes and trials |
| 5 | critical | `benjamini_hochberg` passes NaN p-values and then ranks the rest wrongly |
| 6 | critical | The p-value is anti-conservative with few weeks (27% false passes at 2 weeks, nominal 5%) |
| 7 | critical | The trial count depends on the working directory, the registry the caller passes, the spelling of the hypothesis id and a free `alpha` |
| 8 | important | `passes_bar` is fixed at the trial's own count, so the first trial of a family is judged at full alpha forever |
| 9 | important | Placebo blind spots: no-op shuffles reported as informative, a writable read counter, zero placebo bets not flagged |
| 10 | important | No price or size bounds: mid 0 or 1 crashes the run after both passes, mid > 1 gives a negative cost, `inf` stake accepted |
| 11 | important | Markets that resolved before their own decision time vanish without a count (an F2 cousin for H4) |
| 12 | important | Holdout seal: rows sit in the caller's `Dataset`, empty unlock file accepted, access log deletable, split file deletable and not recorded |
| 13 | important | Interleaved holdout weeks have no embargo; must be settled before `fix_split` on real data |
| 14 | important | Trial log: two writers break the chain for good, a half-written line gives a raw `JSONDecodeError`, a recomputed chain isn't detectable |
| 15 | important | Sixteen new mutations survive, including No-side pricing and the p-value formula |
| 16 | important | The trial line can't reproduce or judge a trial: no alpha, placebo seed, split, or strategy source |
| 17 | important | `Dataset` accepts naive datetimes, duplicate markets and duplicate outcomes (settlement and `resolved()` then disagree) |
| 18 | important | `open_markets()` rescans from the start: run time grows with the square of the number of decision times |
| 19 | minor | Report wording and small leftovers |

---

### 1. A run that raises or is interrupted logs no trial (critical)

**Evidence**
- `harness.py:251` appends the trial only after both passes, the bootstrap and the curve have finished. Any exception before that, including `KeyboardInterrupt`, leaves nothing in the log.
- `tests/research/test_harness.py:86` asserts `trials() == []` after a raising run, so the suite pins the hole.
- Probe (synthetic, no edge, zero cost):
  - A coin-flip strategy rebuilds its own P&L from `view.resolved()` (allowed: past outcomes) and raises at the last decision if it's losing.
  - Of 300 attempts, **164 raised and were never counted**; 136 were logged. The family count, and so the bar, saw less than half the tries.
  - A strategy that raises `KeyboardInterrupt` leaves **0** trials.
- A human watching a strategy print its running P&L can do the same with Ctrl-C.
- A crash inside the harness has the same effect. A quote at mid 0 or 1 raises `ZeroDivisionError` in `cost_curve` after both passes (#10), so that trial is lost too.

**Fix**
- Write a chained "started" line for the trial before the first pass. It counts toward the family from that moment.
- Write the result as a second line, or as a "raised: <type>" line from a `finally` that also catches `BaseException`.
- A hard kill then still leaves the started line.
- `count()` counts started trials.
- Flip `test_harness.py:86`.

### 2. Fills at any quote, however old (critical)

**Evidence**
- `_fill` (`harness.py:84-88`) fills at `view.quote()`, the latest quote at or before `t`, with no limit on its age. `quote_age_min` is stored on each bet and never used.
- In `make_world`, yesterday's market is still open at today's decision time (it resolves at 23:00 on its target day). Its latest quote is the one 3h after its own decision, already moved toward the outcome. Its `late` signal, which *is* the outcome, is now in the past.
- Probe on `make_world(edge_sd=0.0)` (no edge), skipping the doc's `decide_at == view.t` filter:
  - **Signal version** (reads `late`): passes the bar with p ≈ 0. The placebo is informative and loses, which reads as a clean pass. Every fill was at a quote 21.0h old.
  - **Price-only version** (buys the side the price moved toward since the pre-decision quote): passes the bar with p ≈ 0. The placebo is "not informative".
- Real price history has gaps of hours (review 01 F3). A forecast or observation can be fresher than the last price point, so this happens with honest code, not only with the synthetic temptation.

**Fix**
- Add `max_quote_age` to `run` (recorded in the trial). An order whose latest quote is older is not filled.
- Count those orders as `stale` in the report and the headline, the same way as `unsettled`.
- Report the quote-age distribution of fills.

### 3. Order objects are read again at settlement (critical)

**Evidence**
- `_fill` doesn't check the type of the order. `Fill` keeps the strategy's own object (`harness.py:88`), and `_settle` reads `f.order.market_id`, `.side` and `.size` again after every decision has been made (`harness.py:110-125`).
- **Sneaky probe**, no edge:
  - The strategy returns `SimpleNamespace` orders and keeps them.
  - At a later decision, `view.outcome(m)` legitimately shows the result, and the strategy rewrites `side` to the winner.
  - The run passes the bar with p ≈ 1e-250, and it picks the winning side on every settled bet that resolved before the last decision.
  - No private attribute is touched.
- **Careless probe**: one mutable order object reused in a loop. 2,400 bets are settled against **80** distinct market ids (the last one of each day). The numbers are wrong and nothing says so.
- A real `Order` isn't safe either: `object.__setattr__(order, "side", "no")` works on a frozen dataclass.

**Fix**
- Accept only `type(o) is Order`.
- Copy `market_id`, `side` and `size` into the `Fill` as plain values at commit time, with `size` a finite float and not a bool.
- `_settle` reads only the `Fill`.

### 4. State outside the instance carries across passes and trials (critical)

**Evidence**
- `copy.deepcopy` (`harness.py:94`) copies instance attributes only. It doesn't touch class attributes or module globals, and a deep-copied function is the same function, closure included.
- **Class-level `seen = set()`** ("don't bet twice"): the real pass makes 2,400 bets and the placebo makes **0**. The report prints "0 bets, n/a per bet" and nothing flags it.
- **Module-level accumulator** of resolved outcomes (an H4-style "history of similar markets", keyed here by market id as the extreme case of a cell), no edge, two trials in one process:
  - Trial 1 makes 0 real bets. Its placebo pass already has the real pass's outcomes and makes 2,340. That placebo is hidden as "not informative".
  - **Trial 2 passes the bar with p ≈ 0**: every settled bet wins, because the cache holds outcomes from the end of the previous pass.
- The docs (`research-harness.md`, "Writing a strategy") warn only about closures.

**Fix**
- Run each pass in a fresh interpreter (a `multiprocessing` spawn context). Module globals and class attributes then start clean, and the stack holds only the visible data.
- If an in-process mode stays (for tests that observe through closures), the trial line and the report must say `isolated: false`.
- In both modes, flag a placebo with zero bets while the real pass has bets, and a "not informative" placebo whose fills differ from the real pass.

### 5. Benjamini-Hochberg passes NaN (critical)

**Evidence**
- `trials.py:141` sorts by p-value. NaN compares false with everything, so its position depends on input order, and `order[:k]` can include it.
- `one_sided_p` returns NaN for a cell with no bets or a one-point range (`harness.py:144`). That is exactly what thin H4 cells produce.

| input | `benjamini_hochberg(·, 0.05)` | correct (NaN never passes, m = 3) |
|---|---|---|
| `[nan, .001, .002]` | T, T, T | F, T, T |
| `[.001, nan, .002]` | T, T, T | T, F, T |
| `[.04, nan, .001]` | T, T, T | F, F, T |
| `[.001, .002, nan]` | T, T, F | T, T, F |

The third row also passes 0.04, which fails its own rank (0.04 > 2/3 × 0.05).

- Hand checks without NaN all match: `[.01,.02,.03,.04,.05]` all pass; `[.001,.02,.5]` gives T, T, F; ties `[.02,.02]` and `[.03,.03,.5]` give T, T(, F); `[.05]` passes and `[.0501]` doesn't; `[.012,.011,.04,.9]` gives T, T, F, F.
- Bonferroni matches by hand: n = 1, 3, 7, 40 give p_max 0.05, 0.01667, 0.007143, 0.00125 and z 1.645, 2.128, 2.450, 3.023.

**Fix**
- NaN, and any value outside [0, 1], never passes and is ranked last.
- Keep it in m (each pre-registered cell is a test).
- Add an input-order test.

### 6. The p-value is anti-conservative with few weeks (critical)

**Evidence**
- `one_sided_p` (`harness.py:141-146`) is `norm.sf(mean / ((hi − lo) / 3.92))` from the week-block percentile range. Nothing requires a minimum number of weeks or bets.
- Null simulation (synthetic fair coins at 0.5, zero cost, 10 bets a day, 300 seeds), rejection rate at p < 0.05 (nominal 0.05):

  | weeks | 2 | 3 | 4 | 8 | 26 |
  |---|---|---|---|---|---|
  | current p | 0.270 | 0.160 | 0.170 | 0.087 | 0.060 |
  | cluster-robust t with G−1 df (2,000 seeds) | 0.030 | 0.055 | 0.061 | 0.059 | 0.046 |

- The report has no "too little data" state: `passes_bar` can be true after two weeks.

**Fix**
- Compute p from a cluster-robust t on week totals with G − 1 degrees of freedom: ratio estimator, SE = sqrt(G/(G−1) · Σ(T_g − mean·n_g)²) / N.
- Below a minimum number of weeks (`MIN_WEEKS`, suggest 8), give no p-value: NaN, `passes_bar` false, and the report says "too few weeks to judge".
- Keep both bootstrap ranges in the report.

### 7. The trial count can be dodged without trying (critical)

**Evidence**
- **Working directory**:
  - `DEFAULT_PATH`, `DEFAULT_SPLIT`, `DEFAULT_UNLOCK` and `DEFAULT_ACCESS_LOG` are relative paths (`trials.py:19`, `holdout.py:17-19`).
  - Probe: two scripts in sibling folders each fixed a *different* split and wrote to their own `data/research/trials.jsonl`. Each saw `count("H4") == 1`.
  - A notebook started from `notebooks/` gets a fresh log, a fresh split and the bar for n = 1.
- **Caller's registry**: `run` takes `registry` and `sealed` from the caller (`harness.py:211-212`). A fresh `TrialRegistry(tmp)` per trial gives n = 1 every time.
- **Spelling**: `family_of` splits at the first dot with no format check. `"H4-a"`, `"h4.a"`, `" H4.a"`, `"H4 .a"`, `"H4_v2"`, `""` and `"Н4.a"` (Cyrillic Н) are all separate families.
- **Alpha**: `alpha` is a free argument of `run` (`harness.py:212`). `alpha=0.99` is accepted and recorded only implicitly as `bar_p_max`.

**Fix**
- Anchor the defaults to the repo root (`Path(__file__).resolve().parents[3] / "data/research"`).
- Make `registry` and `sealed` optional, defaulting to the anchored ones. When another path is used, say so in the report and the trial line.
- Validate hypothesis ids against `^H[0-9]+(\.[a-z0-9_-]+)*$`.
- Make alpha a module constant, or record it and print it whenever it isn't 0.05.

### 8. The bar is fixed at the trial's own count (important)

**Evidence**
- `harness.py:236-237` and the `bar_p_max` field of the headline: trial k is judged at alpha / k.
  - The first trial of a family is judged at alpha, and its "passes" stays in the log after 49 more trials.
  - "Best of the family" needs the family's count *now*.
- A validation run is judged against every train trial in its family. That is conservative, not a leak, but it isn't written down.

**Fix**
- Add `registry.passes(trial_id)` (or `family_bar(family)`) that uses the current count.
- The docs say a family is judged that way.
- Write down what a validation run is judged against.

### 9. Placebo blind spots (important)

**Evidence**
- **Constant within a date.** A signal with the same value on every market of a date (a city-wide forecast copied to each bucket), or only one market per date, makes the shuffle a no-op. The placebo was identical to the real run but reported informative (`reads > 0`, `harness.py:247`).
- **Writable counter.** `View.signal_reads` is a public, writable call counter (`strategy.py:132`, `:169`). Setting it to 1 marks a price-only strategy "informative". Resetting it to 0 hides a real placebo: a planted-edge strategy passed while the report printed "not informative" instead of the placebo's numbers. It counts calls, not signals returned, so `view.signals("x", "nonexistent")` also counts.
- **Unchecked placebo bets.** The placebo's bet count is never compared with the real one: zero placebo bets (#4) isn't flagged.
- **One draw, grouped by date only.** The placebo is a single seed-0 draw, grouped by `(date, signal name)` only. With real data this mixes cities and scales (a NYC forecast moved onto a Miami bucket), so a placebo can lose far more than "about the costs" and still look reassuring. It also can't catch a leak carried *in* a signal (an outcome stamped early by an adapter): that shows up as real wins with a losing placebo.

**Fix**
- Mark the placebo "not informative" when its fills equal the real fills, not by a counter.
- Count signals returned, on a private counter.
- Flag a placebo bet count of zero, or far from the real count.
- Let the dataset give a placebo group per market (default: date).
- Optionally, run 20 seeds and report a permutation p.
- State in the docs that a losing placebo is not evidence of a clean signal.

### 10. No price or size bounds (important)

**Evidence**
- Hand recomputation of a 4-order run (Yes at 0.30 won, No at Yes-mid 0.70 lost, Yes at 0.55 won with $5, one market never resolved) matches the harness to 1e-6 in cost, profit, per-bet, staked and unsettled. The formula is right.
- The edges aren't guarded:

  | case | what happens |
  |---|---|
  | mid 0 (Yes), mid 1 (No), mid −0.1 | `ZeroDivisionError` in `cost_curve` at 0c, after both passes, so the trial isn't logged (#1) |
  | mid 1 or 0.99 (Yes) | fills at a cost above $1 |
  | mid 1.2 (No) | cost **−0.18** |
  | size `inf` | accepted, profit NaN |
  | size `True` | accepted as $1 |

- The weather rule bounds prices at 5-95c (`rule.py` `MIN_PRICE`/`MAX_PRICE`). The generic harness has no bound.

**Fix**
- Refuse quotes outside (0, 1) when the `Dataset` is built.
- Refuse fills whose cost is 1 or more.
- Require a finite float size above 0 that isn't a bool.

### 11. Markets that resolved before their decision time vanish silently (important)

**Evidence**
- `open_markets()` drops a market whose outcome is at or before `t` (`strategy.py:156`).
- A market that resolved before its own `decide_at` is never offered and never counted. Probe: two markets, one resolved before its decision, gives 1 bet, 0 unsettled, and nothing in the report.
- For H4, "by date" markets resolve early when the answer is Yes. If decision times are set from the scheduled end, the early Yes markets drop out and the sample leans to No. That is the same class as the early-close filter in review 01 F2.

**Fix**
- Count them per run (bettable markets resolved at or before their `decide_at`), in the report and the headline.
- The adapter must set `decide_at` from the scheduled end, never from the actual resolution time (see "Fit for real data").

### 12. Holdout seal (important)

**Evidence**
- **The caller holds the holdout.** `run` restricts the data, but the caller's `Dataset` holds every holdout row. The most likely H4 mistake is plotting calibration on everything before calling `run`.
  - A strategy walking the stack (`inspect.currentframe().f_back...`) reached `run`'s `data`: latest day 2026-07-29 in a train run, with holdout from 2026-07-20.
  - `view._data` stays within the visible split, but gives the split's future outcomes (no edge, passes with p ≈ 0). This is documented and acceptable for honest code.
- **The unlock file:**
  - an empty file unlocks (note `''`)
  - a strategy can create it (probe: created from inside `run`)
- **The reuse flag lives only in the access log.** Deleting `holdout_access.jsonl` makes a third use look like the first, with no flag and no warning. The log isn't chained.
- **The split file:**
  - deleting `split.json` lets `fix_split` write a different split
  - no trial line records the split, so the change is invisible
  - `SplitSpec()` with no holdout at all is accepted
  - one `split.json` serves every hypothesis

**Fix**
- Give the seal a load-time door: `SealedSplit.visible(dataset)`, which drops holdout dates, and say adapters must use it.
- Require a non-empty unlock note.
- Chain the access log (reuse the registry's chain helper) or write holdout accesses into the trial log.
- Record a hash of the split spec in every trial, and refuse a run whose split hash differs from earlier trials in the family.
- Refuse a `SplitSpec` with no holdout.
- Note: a process boundary (#4) is also what stops the stack walk.

### 13. Interleaved holdout weeks have no embargo (important; decision before `fix_split` on real data)

**Evidence**
- `_part` (`holdout.py:46-54`) makes every Nth week holdout, with train weeks on both sides.
- Weather regimes last days, so neighbouring train weeks carry the holdout week's weather.
- With H4's 7-day horizon, a train market targeting the week after a holdout week trades *during* it, and its prices are train data.
- The split is by target date only.

**Fix**
- Add `embargo_days` to `SplitSpec`: dates within that many days of a holdout date are neither train nor validation.
- The user chooses tail-only or interleaved-plus-embargo before the first real `fix_split` (see "Decision needed").

### 14. Trial log robustness (important)

**Evidence**
- **Two writers.** Four processes appending 30 trials each wrote **4 lines**, with 116 errors and a duplicate trial id. `verify()` then fails at line 2 and every later append is refused. There is no lock (`trials.py:73-95`). Parallel search workers would do this.
- **A crash mid-write** leaves a partial line. The next append raises a raw `JSONDecodeError`, not `RegistryError`.
- **A rewrite with recomputed hashes goes unnoticed.** Deleting a middle trial and recomputing the chain (a dozen lines of Python) passes `verify()`. The chain has no secret. `research-harness.md` and the `trials.py` docstring say edits "by hand or by another tool" are detected, which is true only for tools that don't recompute.
- **Fine as is:**
  - converting the file to CRLF still verifies, and so does appending afterwards (`splitlines` strips `\r\n`)
  - non-ASCII ids are escaped by `json.dumps`, so the bytes are pure ASCII and the hash is the same on both platforms
  - a UTF-8 BOM gives a `JSONDecodeError`: loud, acceptable

**Fix**
- Put a cross-platform lock around `verify` + `append`, using an OS lock that is released when the process dies (`fcntl.flock`, `msvcrt.locking`). A plain lock file left behind by a hard kill would block every later append.
- Turn parse errors into `RegistryError` with the line number.
- Add `registry.head()` (last line's hash) and write in the docs that anchoring it somewhere else (a commit) is what makes rewrites and tail deletions visible.
- Fix the "by another tool" wording.

### 15. Sixteen new mutations survive (important)

These are listed in the mutation table below. The ones that matter:

- **N12: No side priced at the Yes mid.** Nothing checks a No fill against its quote. `test_every_bet_pays_the_cost` recomputes the cost from the bet's own `mid`.
- **N15, N16, N17, N35:** the week bootstrap, the range used for p, the 1.96 constant and the zero-range guard can all change unseen. `one_sided_p` has no unit test.
- **N8, N9, N10:** the side, size and no-quote checks in `_fill` have no tests.
- **N19:** removing `deepcopy` is unseen, because no test has a stateful strategy.
- **N18:** a run-to-run random placebo seed is unseen. `run` uses `PLACEBO_SEED` today; the mutation goes the other way because the seed is already constant.
- **N20:** a fingerprint that ignores signals is unseen.
- **N21:** a bar that counts every family is unseen.
- **N22:** the headline's `placebo_informative` is computed separately from the report's (`harness.py:247` and `:260`), so changing one is unseen.
- **N25:** `verify` accepts a line with no `prev` when it's the first line.
- **N27:** BH with `<` instead of `<=` is unseen.
- **N6:** `_until` with `>=` is unseen (stricter, not a leak).

### 16. The trial line can't reproduce or judge a trial (important)

**Evidence**: the trial record holds `costs`, `family`, `fingerprint`, `git_commit`, `git_dirty`, `headline`, `hypothesis`, `n_bets`, `params`, `prev`, `split`, `strategy`, `trial_id` and `ts`.
- Missing: alpha, placebo seed, split spec hash, `max_quote_age` (once #2 is fixed), isolation mode (#4), and the strategy's code.
- Two different strategies with the same `name` and `params` are indistinguishable.
- `git_dirty` is repo-wide, and a strategy written outside the repo isn't identified by the commit.

**Fix**
- Add those fields.
- Add `source_sha` from `inspect.getsource` (None if unavailable).

### 17. `Dataset` accepts inputs that make numbers silently wrong (important)

**Evidence**
- An all-naive-datetime dataset runs. Mixed naive and aware data fails loudly, but naive local times in different zones would compare wrong without any error.
- Duplicate outcomes for one market are accepted: `resolved()` shows both (`[True, False]`), while settlement uses the last (`False`).
- Duplicate market ids are accepted (`by_id` keeps the last one, `markets` keeps both).

**Fix**: refuse naive datetimes, duplicate market ids, more than one outcome per market, and rows for unknown markets.

### 18. Run time grows with the square of the decision times (important for H4)

**Evidence**
- `open_markets()` walks `data.markets` from the start on every call (`strategy.py:151-157`).
- With one decision time per market (H4's "fixed offset before each market's end"):

  | markets | run time |
  |---|---|
  | 2,000 | 0.8s |
  | 4,000 | 2.9s |
  | 8,000 | 11.4s |

- At 100,000 markets that extrapolates to about half an hour per run, and about 4.5 hours with three offsets.

**Fix**: keep an index by `decide_at` and an open set that updates as `t` advances. This is behaviour-preserving, and the existing tests cover it.

### 19. Minor

- `Report.lines()` prints "n/a (no bets)" when the 10c curve point is exactly 0.0 (`harness.py:188`, `if last`).
- The headline and the report compute `placebo_informative` twice (see N22).
- `_decide`, `_settle` and `cost_curve` can be imported and called without logging. Say in the docs that results from them don't count.
- Profit per bet mixes stake sizes; per dollar staked would compare variable-size strategies fairly.
- `verify()` reads the file twice, and `append` reads it a third time (`trials.py:61`, `:66`, `:74`).

---

## Checked and sound (don't redo)

- **The `t` boundary** for quotes, signals, outcomes, `resolved()` and `open_markets()`: data at exactly `t` is known and one tick later isn't (`test_snapshot.py:38-52`). N1-N5 are caught.
- **`view._data` is the visible split only** (`harness.py:223`, `:226`). Holdout rows aren't in it. The `View` returns tuples of frozen records, and `_cut` returns copies.
- **The split doesn't move with the data.** `_part` (`holdout.py:46-54`) uses only the fixed dates in the spec and `WEEK_EPOCH`, nothing derived from the dataset. Adding data later never moves an existing date between parts.
- **Second holdout use, "flag, don't refuse":** not safe as built, because deleting the access log erases the flag (#12). It becomes acceptable once the access log is chained and the final holdout evaluation writes to the trial log. I'm keeping the earlier choice (flag) and not proposing to flip it.
- **The bootstrap is imported, not copied** (`harness.py:31`), so it can't drift from the weather package's.
- **The cost and settlement formula**, recomputed by hand on four orders including a No side and an unresolved market (#10).
- **Bonferroni and BH are correct when no p-value is NaN**: seven BH cases and four Bonferroni cases by hand (#5). Ties never split at the step-up boundary.
- **The shuffle** is seeded, deterministic and grouped by `(date, name)` in sorted order. Prices, outcomes and timestamps stay where they were (`test_shuffle_moves_signal_values_within_date_only`; P1 and P2 are caught).
- **The hash formula.** The chain-rewrite probe (#14) recomputed every line's hash independently with `hashlib.sha256(line)`, and `verify()` agreed.
- **Trial log encoding.** CRLF conversion and non-ASCII ids keep the chain valid (#14).
- **The cost curve** re-prices the same fills (`harness.py:134-138`). It is monotone in cost, and `break_even` is the weather function.

## Mutation results

Each mutation was run on a fresh copy, with the pattern asserted to occur exactly once and the file asserted changed, against `tests/research` (54 tests).

**Builder's list: all caught, matching `06`.**

| id | mutation | result | caught by |
|---|---|---|---|
| M0 | none (control) | 54 passed | |
| MX | `raise ImportError` at the top of the copied `strategy.py` | 2 collection errors | proves the copy is imported |
| L1 | lookahead check removed | 4 failed | `test_reading_the_future_raises`, `test_asking_past_t_raises` ×3 |
| L2 | outcome readable before it resolves | 3 failed | `test_reading_an_outcome_before_commit_raises`, `test_data_one_tick_after_t_is_not`, `test_open_outcome_raises` |
| H1 | no unlock needed | 2 failed | `test_holdout_needs_the_unlock_file`, `test_every_access_is_logged` |
| H2 | `train_days` also returns holdout | 8 failed | sentinel ×2, `test_search_api_never_returns_a_holdout_day`, others |
| H3 | `visible = data` | 2 failed | sentinel ×2 |
| T1 | trial not appended | 4 failed | `test_same_strategy_twice_logs_two_trials` and 3 more |
| C1 | cost = mid | 4 failed | `test_every_bet_pays_the_cost` and 3 more |
| C2 | added cost dropped | 4 failed | same as C1 |
| P1 | no shuffle | 2 failed | `test_placebo_of_planted_edge_loses`, `test_shuffle_moves_signal_values_within_date_only` |
| P2 | shuffle across dates | 1 failed | `test_shuffle_moves_signal_values_within_date_only` |

**New mutations (37). 21 caught, 16 survive.**

| id | mutation | result |
|---|---|---|
| N1 | quotes see 1µs past `t` | caught (`test_data_at_exactly_t_is_known`, `test_data_one_tick_after_t_is_not`) |
| N2 | signals see 1µs past `t` | caught (`test_data_one_tick_after_t_is_not`) |
| N3 | `outcome()` 1µs early | caught (same) |
| N4 | `resolved()` 1µs early | caught (same) |
| N5 | `open_markets` keeps a market resolving exactly at `t` | caught (`test_open_markets_are_listed_unresolved_and_bettable`) |
| N6 | `_until`: `>` to `>=` | **survives** |
| N7 | fill at the first quote after `t` | caught, only indirectly (`test_planted_edge_is_found`, `test_no_edge_loses_about_its_costs`) |
| N8 | side check removed | **survives** |
| N9 | size check removed | **survives** |
| N10 | no-quote check removed (fill at 0.5) | **survives** |
| N11 | Yes/No flipped at settlement | caught (planted edge, no-edge, placebo) |
| N12 | No side priced at the Yes mid | **survives** |
| N13 | unsettled settled as losses | caught (`test_orders_on_markets_that_never_resolve_are_counted`) |
| N14 | fee only on losers | caught (`test_every_bet_pays_the_cost`) |
| N15 | week bootstrap becomes per bet | **survives** |
| N16 | p from the date range | **survives** |
| N17 | 1.96 → 1.0 in `one_sided_p` | **survives** |
| N18 | placebo seed random per run | **survives** |
| N19 | `deepcopy` removed | **survives** |
| N20 | fingerprint ignores signals | **survives** |
| N21 | bar counts every family | **survives** |
| N22 | headline `placebo_informative` always true | **survives** |
| N23 | hash ignores the headline | caught (`test_edits_outside_the_api_are_detected[change]`) |
| N24 | chain checked on the first line only | caught (`[change]`, `[drop]`, `[swap]`) |
| N25 | `verify` accepts a line without `prev` | **survives** |
| N26 | BH sorted descending | caught (`test_benjamini_hochberg`) |
| N27 | BH `<=` → `<` | **survives** |
| N28 | Bonferroni divides by n + 1 | caught (`test_bar_rises_with_trials`, `test_same_strategy_twice_logs_two_trials`) |
| N29 | family = whole id | caught (`test_counts_per_family`) |
| N30 | holdout week off by one | caught (5 tests) |
| N31 | access log not written | caught (3 tests) |
| N32 | tail after `holdout_from` goes to validation | caught (4 tests) |
| N33 | second use not flagged | caught (`test_second_use_is_flagged`) |
| N34 | `fix_split` accepts a change | caught (`test_split_is_fixed_once`) |
| N35 | zero-range guard removed from `one_sided_p` | **survives** |
| N36 | `open_markets` ignores the split | caught (`test_open_markets_are_listed_unresolved_and_bettable`) |
| N37 | placebo bets dropped | caught (2 tests) |

## Claims spot-checked

| # | claim (source) | holds? | evidence |
|---|---|---|---|
| 1 | "the branch only adds files" (06) | yes | `git diff --name-status bc82691 7283552^2`: only `A` lines. `M AGENTS.md`/`ROADMAP.md` in `bc82691..7283552` come from main's side |
| 2 | 366 tests, 312 + 54 new (06) | yes on the Mac | `uv run pytest`: 366 passed; `tests/research`: 54. The 312 on Windows can't be checked here [?] |
| 3 | validation sees train as history, bets only on validation dates (06, doc) | yes | `harness.py:218-224`, `test_harness.py:153` |
| 4 | the registry refuses `split="holdout"` (06) | yes | `trials.py:71-72`, `harness.py:221-222` |
| 5 | the commit recorded is the package's own repo (06) | yes | `trials.py:75`. `git_dirty` is repo-wide, and a strategy outside the repo isn't covered (#16) |
| 6 | "every `run` appends a trial ... no way to opt out" (doc) | **no** | #1, #7 |
| 7 | edits to earlier lines are detected "by hand or by another tool" (doc, `trials.py` docstring) | partly | naive edits yes; a recomputed chain no (#14) |
| 8 | "holdout dates never reach a strategy" (doc) | through the `View` and `view._data`, yes | a stack walk reaches them (#12) |
| 9 | deep copy resets state; "state in a closure is shared" (06, doc) | partly | class attributes and module globals are shared too (#4) |
| 10 | data at exactly `t` is known, tested on both sides (06) | yes | `test_snapshot.py:38-52`; N1-N5 caught |
| 11 | a price-only strategy gets an identical placebo marked "not informative", with a test (06) | yes, but | the mark is a writable call counter (#9) |
| 12 | Unsettled orders are counted, not dropped (06) | yes | `harness.py:248`, test at `:276`; N13 caught |
| 13 | a different split later raises (doc) | through the API | deleting `split.json` bypasses it, and nothing records the old split (#12) |
| 14 | a second holdout use is flagged (06, doc) | yes | deleting the access log removes the flag (#12) |
| 15 | the bootstrap is the weather package's own functions (doc) | yes | imported at `harness.py:31`, no copy to drift |
| 16 | every fill pays mid + added + fee, same formula (doc) | yes | hand recomputation to 1e-6 (#10), C1/C2/N14 caught. But no price bounds |
| 17 | the mutation table, H3 found and fixed by interleaving (06) | yes | all 12 reproduced; H3 fails both sentinel tests |
| 18 | "the only paths it touches are `data/research/...`" (doc) | relative to the working directory | #7 |
| 19 | the cost curve re-prices the same picks (06) | yes | `harness.py:134-138`. Keeping the marginal picks at higher cost makes the break-even conservative, not optimistic |

## Fit for real data (H4 and later)

What the harness can't express yet:

- **Several decision times per market.** H4 asks at 1h, 24h and 7d before the end. Today each would be a separate `Market` row with its own id, duplicating quotes and outcomes, and the three are strongly dependent.
- **Decision time from the scheduled end.** `decide_at` must come from the end date known in advance, not the actual resolution time (#11).
- **50/50 resolutions.** `Outcome.won` is a bool. A 0.5 payout can't be written. Voided markets become "unsettled".
- **Fees per market.** `Costs` is one fee rate with exponent 1 for the whole run. H4 needs the fee rate per category; H6 has a market with exponent 2.
- **Spreads per band, asks, depth, partial fills.** Every order fills in full at mid + one added cost. Review 01 F1 showed the mid sits furthest below the ask exactly where a rule looks hardest (cheap contracts).
- **Stale prices.** #2. `max_quote_age` is needed before any real data.
- **The calibration test itself.** H4's first stage is a per-cell test of outcome frequency against price (binomial), not a strategy P&L. The harness has BH but nothing that computes per-cell calibration p-values or applies BH to a family's logged trials.
- **Signals not tied to one market** (BTC spot, a city-wide forecast) have to be copied onto every market, which interacts with the placebo grouping (#9).
- **Dependence beyond the date.** Mutually exclusive markets of one event (temperature buckets, election candidates) are clustered only by date.
- **Scale.** #18.

**Unknowable without real data** (don't claim these are solved):

- what a history point is: mid, last trade, or something else, and how often each (F3)
- how stale quotes are at typical decision times, per category
- how many markets resolve before their scheduled end, and on which side
- how often markets resolve 50/50 or are voided
- the real spread by price band and category, and depth at $20-100
- the fee schedule per category over the sample period
- the lag between when a value is "about" and when it was available (signal timestamps)
- how many markets fall in each H4 cell, and so the power per cell
- the real run time at full size
- whether `classify.py` categories are stable across the sample

## Platforms

- **Line endings.** Both JSONL logs are written in binary with `\n`, so Windows writes no CRLF. The reader tolerates CRLF, and the chain still verifies after conversion (#14). `split.json` is written in text mode (CRLF on Windows) and isn't hashed, so that's harmless. `.gitattributes` doesn't apply because `data/` is gitignored.
- **Hash input.** `json.dumps` with `ensure_ascii` and `sort_keys`, and `repr` floats, give the same bytes on both platforms for the same Python. The `fingerprint` sort never compares mixed types.
- **Paths.** Everything goes through `pathlib`. The defaults are relative to the working directory (#7). The tests use `tmp_path` objects and write no paths into strings (unlike the 04 R2 TOML case).
- **Locking.** There is none (#14). On Windows, appends from two processes aren't atomic in any way the code relies on.
- **Time zones.** Aware UTC is assumed but not enforced (#17). The split uses plain dates.
- **Sorting.** Code-point order, not locale-dependent.
- **Not run on Windows here** [?]. The fixes for #4 (spawn) and #14 (lock) need a Windows run before they're called done.

## Decision needed from the user

**The holdout shape for real data, before the first `fix_split`:**
- **tail only:** one contiguous block at the end, simplest and no leakage between neighbours, but the holdout covers one season
- **interleaved weeks plus an embargo:** spread across seasons, but each holdout week costs about two more weeks of data (#13)

Agent 2 can build `embargo_days` either way. The choice only has to be made before real data is split.

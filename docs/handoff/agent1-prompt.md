# Agent 1 review: the research harness (`src/pmscan/research/`)

You are **Agent 1** (Opus, extra high thinking). You did not write this code, you are the independent check. Review it blind, decide if it is ready to be wired to real data (the H4 calibration study and later hypotheses), and write the prompt Agent 2 will follow. You do not edit `src/` or `tests/`.

## Context

`pmscan` is a read-only Polymarket project (no wallet, no orders, public endpoints only). Its second part tests whether free weather forecasts beat Polymarket's daily-high temperature prices. The **research harness** is a separate, generic layer built on 2026-12-09 on the PC: it runs any "strategy" over a dataset with costs, refuses lookahead, keeps a sealed holdout, logs every trial in a hash-chained file, and runs a placebo and a cost curve. It has only ever run on **synthetic data**. Nothing real is wired to it. It is merged into `main` (merge commit `7283552`, branch point `bc82691`; the code commits are `afdf23c`, `5814d3e`, `91e5ab2`, `df8b207`, `f598d34`, `d1da360`, `14f4817`). Its purpose is to stop us fooling ourselves when we test many ideas, so the question is: **can a strategy, or a careless search loop, get an answer out of it that it should not be able to get?**

Size: about 800 lines in `src/pmscan/research/` (`strategy.py`, `harness.py`, `holdout.py`, `trials.py`, `synthetic.py`) and about 640 in `tests/research/`. Baseline: 366 tests pass offline on the Mac (`uv run pytest`).

## Read first, in this order

1. `AGENTS.md`: project rules and the things that bite.
2. `docs/handoff/agents.md`: the three roles.
3. `docs/handoff/06-research-harness-summary.md`: the builder's summary. **Its claims are things to verify, not facts.**
4. `docs/research-harness.md`: what the harness promises to guard.
5. `docs/handoff/01-review-findings.md` and `04-review-findings.md`: the style of mistakes found in the weather harness (a cost model that ignored real ask prices, a filter that used hindsight, tests that broke on Windows, a test that imported the thing it tested). Expect cousins of these here.
6. `src/pmscan/research/strategy.py`, then `harness.py`, `holdout.py`, `trials.py`, `synthetic.py`.
7. `tests/research/` (all four files plus `test_snapshot.py`).
8. For comparison only: `src/pmscan/weather/backtest.py` and `src/pmscan/weather/rule.py` (the harness reuses its cost function and bootstrap).
9. `docs/hypotheses.md` and `docs/paper-test-design.md`: what the harness will be used for, so you can judge whether it fits.

## Hard rules

- **Stay blind.** Do not open `data/` at all (including `data/backtest.log`, `data/datacheck.md`, `data/paper.csv`). Do not run `pmscan backtest`, `check`, `scan`, `score` or `datacheck`. Do not write any result, profit or win rate anywhere. The synthetic data in `research/synthetic.py` and `tests/` is fine.
- **Frozen, do not touch:** `src/pmscan/weather/rule.py`, `tests/weather/test_golden.py` and its fixtures, `tests/weather/test_leaks.py`.
- **No edits to `src/` or `tests/`.** Mutation and scratch work goes in a copy under `/private/tmp/claude-501/s/088175722806/scratchpad` (copy `src/`, `tests/`, `pyproject.toml`; check the copy's `pmscan` is the one imported before trusting a result).
- Tests stay offline. Always `uv run`, never bare `python` or `pip`.
- No network calls. No wallet, keys or orders.
- Git: pull first. Commit your two deliverables in small plain-worded commits, human-sounding, no AI attribution, no co-author lines. Commits are signed (no `--no-gpg-sign`). Never force-push `main`. If a push returns 403, tell the user; do not switch GitHub accounts.
- Do not touch `ROADMAP.md` or `AGENTS.md`. Agent 0 does that.

## What to verify

Give evidence for each: `file:line`, a commit, a command and its output, or a recomputed number.

1. **Lookahead.** Try to make a strategy see the future through `View` in `strategy.py`: iterating, `dir()`, attributes of the wrapped `Dataset`, returned lists or dicts that are mutable and shared, slicing, `copy`, pickling, exceptions that echo data, the object passed to `Order`. The summary admits the view "only guards its own methods". Decide whether that is acceptable and say what a malicious or merely careless strategy could still reach. Check the `t` boundary on both sides (data stamped exactly at `t`).
2. **Outcome leakage through settlement.** Is an outcome ever readable before the order is committed? Can a strategy order, observe the settlement or the equity curve, and then change later orders (adaptive peeking through the report, the trial log, or shared state between the real and placebo passes)? The strategies are deep-copied; check what a closure or module-level global still shares.
3. **Holdout seal.** Try every route to a holdout day: `holdout_days` without the unlock file, a file that exists but is empty or in the wrong place, relative-path tricks, reading `Dataset` rows directly, `train_days`/`validation_days` with edge-case arguments, `fix_split` called twice or with a different seed or fraction, the access log being edited or deleted, a second use. Is the "second use is flagged, not refused" decision safe? Can the unlock file be created by the code under test? Does the split depend on anything that changes with the data (so it silently moves)?
4. **Trial log.** Verify the hash chain by hand on a small log. Try: edit a middle line, delete the last line, reorder, append garbage, two writers at once, a half-written line after a crash, Windows line endings, non-ASCII hypothesis ids. Check that every `run` writes a trial **even when it raises or is interrupted**. A search loop that can run a trial and not have it counted defeats the multiple-testing bar. Check the family counting (hypothesis id up to the first dot) for ways to dodge the count by renaming.
5. **Multiple-testing bar.** Recompute the Bonferroni and Benjamini-Hochberg numbers on at least three small cases by hand and compare with `trials.py`. Check the direction of every inequality, ties, a single trial, zero trials. Check the p-value (a normal approximation from the week-block range): is it right at the extremes, with very few weeks, with a zero range?
6. **Costs and settlement.** Recompute one small run by hand: price, added cost, fee, stake, win and loss, unsettled markets. Check the Yes/No side handling, a price at 0 or 1, a price outside [0,1], a negative or zero stake, fractional shares, an order placed on a market with no quote at `t`. Compare with the weather `cost_per_share` it reuses: is the reuse correct for a generic order, or does it bake in a weather assumption? Does the cost curve (which re-prices the same picks) overstate or understate anything the weather curve did not?
7. **Placebo.** It shuffles signals within date. Check that it can not be fooled in the other direction: a strategy whose edge is in the signal passes, a strategy with no signal gets flagged "not informative", and one with a **signal that is constant within a date** (so the shuffle is a no-op) is not reported as a clean pass. Check the shuffle's randomness is seeded and reproducible, and that the placebo pass uses the same costs and bet counts.
8. **Bootstrap and summary.** Check the date/week block bootstrap against `weather/backtest.py` (same behaviour? any copy that drifted?), tiny samples, a single date, all-zero profit, and that the verdict wording cannot read "promising" on too little data.
9. **Tests that test themselves.** For each guard, check whether its test could pass without the guard working. `tests/weather/test_leaks.py` has a rule that it must not import the thing it tests; look for the same fault in `tests/research/`. Look for sentinel values that are too easy, tests that assert only "no exception", and fixtures that share code with the implementation.
10. **Mutation check (required).** Copy `src/` and `tests/`, apply one change at a time, run `tests/research`, restore. Include a **no-op control** (must stay green) and a **guard that the pattern matched** (assert the edit really changed the file). Do the builder's 12 (M0, MX, L1, L2, H1, H2, H3, T1, C1, C2, P1, P2) quickly, then **at least 10 new mutations the builder did not list**. Suggested: off-by-one on the `t` boundary in each of quotes, signals and outcomes; hash chain skips a field; chain check compares the wrong line; BH sorted the wrong way; Bonferroni divides by the wrong count; `unsettled` dropped; Yes/No side flipped; fee applied to the loser only; bootstrap block size 1; placebo seed constant across trials; split fraction off by one week; holdout access log not written; `validation_days` includes the tail. A surviving mutation is a finding.
11. **Spot-check at least ten claims** in `06-research-harness-summary.md` and `docs/research-harness.md` against the code (for example: "the branch only adds files", "validation runs see train dates as history but bet only on validation dates", "the registry refuses `split=holdout`", "the commit recorded is the package's own repo", the 54 and 366 test counts, the mutation table). List each claim and whether it holds.
12. **Fit for real data.** Read `docs/hypotheses.md` H4 (calibration study on resolved markets) and decide what the harness cannot yet express (many markets per day, a decision time per market type, markets that resolve to 50/50 or are voided, prices that are stale, thin books and fill risk, partial fills). List what is **unknowable without real data** so the builder does not claim it is solved.
13. **Platforms.** Mac and Windows differences: path handling, line endings in the JSONL log (the repo has `.gitattributes`), file locking, timezone use, locale-dependent sorting, hash input that differs by platform. The weather suite broke on Windows once for exactly this reason.

## Deliverables

**(a) `docs/handoff/07-review-findings.md`.** Open with a verdict: **"Fix first"** or **"Ready"** (for wiring to real data). Then numbered findings, each with severity (**critical** = a strategy or search loop can get an answer it should not, or a number is wrong; **important** = weakens a guard or a test; **minor**), evidence, and a suggested fix. Then the mutation table (control and pattern-match guard included), the claim spot-check list, and the "unknowable without data" list.

**(b) `docs/handoff/agent2-prompt.md`**, a self-contained prompt Agent 2 (Opus, extra high) can be pasted cold. Only write it if there is anything to fix; if the verdict is "Ready", say so and skip it. Follow this spec (cap about 150 lines):

- Role line: Agent 2, the implementer, building from this prompt only; has no memory of this chat.
- A "read first" list in order (`AGENTS.md`, `docs/handoff/07-review-findings.md`, the files to change).
- Fixes **in order, critical first**, each with the finding number, the file, the intended behaviour and the test that must prove it. Prefer small commits, one per fix.
- Files Agent 2 **may** touch (name them: `src/pmscan/research/*`, `tests/research/*`, `docs/research-harness.md`, and the new summary). Files it **may not**: `src/pmscan/weather/rule.py`, `tests/weather/test_golden.py` and fixtures, `tests/weather/test_leaks.py`, `ROADMAP.md`, `AGENTS.md`. Weather code is not to change unless a finding explicitly says so and says why.
- Blindness: never open `data/`, never run `backtest`, `check`, `scan`, `score`, `datacheck`; no results in any file.
- Git rules: small signed commits, plain human messages, no AI attribution, push each, never force-push `main`, merge only with `--no-ff`, never squash; 403 means tell the user.
- Tests stay offline and pass under `uv run pytest`. State the exact count it must end on: **366 plus the number of new tests you require**, and say that number.
- A **mutation re-check of the fixes**: for each fix, show that reverting it turns a test red, and include a no-op control.
- Request `docs/handoff/08-implementation-summary.md`: numbered to match the findings, what changed, commits, test count before and after, mutation table, anything skipped and why, and what still needs the user.

## Closing

When you finish, tell the user: the verdict, how many critical and how many important findings, and the one decision you need from them, if any. Do not paste backtest-style numbers anywhere; there are none to paste, and there must stay none.

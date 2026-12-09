# Build session: research docs and a research-harness skeleton (offline, blind)

You are an Opus agent (extra high thinking) running in your own worktree, on either the user's Mac or their Windows PC. The user is away for about 4 hours and can't answer questions. Another Claude session may be running at the same time (`docs/handoff/pc-prep-prompt.md`, on the PC, in the main checkout); it owns `data/`, `ROADMAP.md` and `AGENTS.md` for now.

**If you're on the same machine as that session:** never touch the main checkout (don't edit, commit, merge, pull or `uv sync` in it), only your worktree. Your worktree needs its own environment, so run `uv sync` there. Don't read or write the main checkout's `data/`. Do **not** run `gwt land` (see Finish): push the branch and stop.

## Read first

`AGENTS.md`, `ROADMAP.md` (especially "Side tracks": research funnel and automation), `docs/handoff/01-review-findings.md` (F17 on the engine seam, F9 on diagnostics), `docs/handoff/05-implementation-summary.md`, and `src/pmscan/weather/` (`backtest.py`, `summary.py`, `diagnostics.py`, `engines.py`) as the prototype to learn from.

## Setup

```
gwt new research-harness     # creates ../polymarket-scanner-research-harness on branch research-harness-work
```

If `gwt` isn't installed (it may not be on Windows), use plain git from the main checkout instead, then work only in the new folder:

```
git fetch origin
git worktree add ../polymarket-scanner-research-harness -b research-harness-work origin/main
cd ../polymarket-scanner-research-harness
uv sync
```

Work only in that worktree. Commit and push the branch (`git push -u origin research-harness-work`) in small steps (roughly 10-15 commits). Never squash, never force-push, never leave any checkout dirty.

## Hard rules

1. **No edits** to `ROADMAP.md`, `AGENTS.md`, anything under `src/pmscan/weather/`, `rule.py`, the existing tests, `config.toml`, or `golden_bets.json`. Those are frozen or owned by the PC session. You may **import** from the weather package read-only (for example the bootstrap helpers), but don't change it. Everything new goes in new files.
2. **Stay blind.** No real backtest results, no `data/backtest/`, no `data/paper.csv`, no real data of any kind. Everything runs on synthetic data and the existing fixtures. No network calls (tests use `httpx.MockTransport` where needed). No downloads. No scans.
3. **No trading code.** No keys, no wallet, no order placement. Read-only forever.
4. Tests are offline and must stay green with the existing suite (`uv run pytest`). If `pmscan` can't import on macOS, see the hidden `.pth` note in `AGENTS.md`.
5. Commit messages: short, plain, human-sounding, no AI attribution lines. Pushing needs the `juanmendoza-dev` GitHub account. If a push returns 403, stop pushing, leave commits local, and say so in the summary.

## Part 1: docs (do this first, about an hour)

1. **`docs/hypotheses.md`**: the hypothesis backlog. Each entry has: id, one-sentence hypothesis, *why the edge should exist and not already be competed away*, outside reference price, entry rule (exact), cost it must beat, kill criteria (with N), data needed, status (`idea` / `designed` / `tested` / `dead` / `promising`), and trial count. Entries: day-before forecast vs price (H1, status "built, verdict not seen"), how fast prices react after a new forecast run (H2), same-day observed temperatures (H3), a calibration study of historical resolved prices by category, price level and time to resolution (H4), and one candidate each from the sports and crypto price-target series (H5, H6; read the scanner spec section 17 and 18 for what the first scan found). Mark kill criteria for H2-H6 as **"proposed, needs the user's approval"**. Add the stop rule: if three hypotheses die, step back before a fourth.
2. **`docs/paper-test-design.md`**: the design for paper trading to be used after any promising backtest. Cover: freezing the rule version and criteria first; sample size from a power calculation (give the formula and a worked example with the weather numbers from review F11); what to log per pick (ask, depth at that price, timestamps, data age, whether a real order of the intended size would have filled); comparison to the backtest on the same measures; closing-line value; kill criteria; no early stopping or peeking; the live-forward period as the final holdout; the step to small real money and its caps. Say clearly what paper trading cannot show.

## Part 2: research-harness skeleton (the rest of the time)

New package `src/pmscan/research/`, new tests under `tests/research/`, and a short `docs/research-harness.md`. Purpose: let a strategy be one function, with everything that protects us from fooling ourselves built into the harness rather than left to discipline.

Build, with tests for each:

1. **`trials.py`, the trial registry.** An append-only JSONL file (default `data/research/trials.jsonl`, path configurable). Each trial records: trial id, hypothesis id, UTC timestamp, git commit and dirty flag, strategy name, parameters, which data split it used (`train`, `validation`; never `holdout`), sample fingerprint, cost assumptions, n bets, and its headline numbers. The count of trials per hypothesis family is always available. Add `significance_bar(n_trials, alpha)` implementing a simple, documented correction for the number of trials (Bonferroni, plus Benjamini-Hochberg over a list of p-values), and say in the docstring what each assumes. Tests: append-only (the file can't be rewritten through the API), counts correct, the bar rises with trials.
2. **`holdout.py`, the sealed holdout.** A split definition (for example by target date, with a start date and optionally every Nth week) stored in a file. Search code only gets `train_days()` and `validation_days()`. `holdout_days()` raises unless an explicit unlock file exists (default `data/research/UNLOCK_HOLDOUT`, created by the user by hand), and every access, allowed or refused, is appended to an access log. Tests: the search API cannot return a holdout row by any public function (check by building a dataset where holdout rows have a sentinel value and asserting the sentinel never appears); the unlock is required; access is logged; a second unlock use is flagged ("holdout already used once").
3. **`strategy.py` + `harness.py`, run a strategy through the harness.**
   - A `Strategy` protocol: given what was knowable at time `t` (a read-only snapshot view), return zero or more orders (`market_id`, `side`, `size`) or nothing.
   - The snapshot view enforces time: asking for any data with timestamp `> t` raises `LookaheadError`.
   - The harness applies costs (spread, taker fee with the same formula `cost_per_share` uses in the weather package; import it read-only), settles bets from outcomes only after the strategy has committed to them, and returns bets with profit.
   - It reports profit per bet, a date-clustered bootstrap range (reuse the weather bootstrap by import), a week-block range, a placebo run (outcomes or signals shuffled within date, seed fixed), a break-even added cost curve, and the number of trials so far.
   - Every run appends a trial to the registry automatically; you can't opt out.
   - Tests on a synthetic market world: a strategy with a planted edge is found; a strategy with no edge loses about its costs; the placebo of the planted-edge strategy loses; a strategy that tries to read the future raises; a strategy that tries to read outcomes before commit raises; running the same strategy twice logs two trials.
4. **Mutation check.** Write a small script in your scratchpad (not the repo) that breaks one thing at a time in a copy of `src/pmscan/research/` and shows the tests catch it: `LookaheadError` check removed, holdout guard removed, trial logging skipped, the cost term dropped, the placebo not shuffling. Report the table in your summary.
5. **`docs/research-harness.md`**: one page. What it protects against, how to write a strategy, how the holdout and trial log work, and what it deliberately doesn't do (no data adapters yet, no real data, no order placement). Leave a clear "next step" for the user: write a first adapter for historical resolved markets, which needs a network that reaches Polymarket.

Do **not** build data adapters, downloaders, calibration code that reads real data, schedulers or anything that touches `data/` beyond the registry and unlock file paths, and don't wire anything into the `pmscan` CLI.

## Finish

1. Full suite green, golden test and existing tests untouched.
2. Write `docs/handoff/06-research-harness-summary.md`: what you built (a table of commits), the mutation table, decisions you made and why, anything you skipped, and what the user should decide next. Keep it short.
3. Push the branch. **Landing it on `main` is a separate step:**
   - If you're on the Mac, with no other session using the main checkout, run `gwt land research-harness`.
   - If another session might be using the main checkout (you're on the PC), **stop after pushing the branch**. Say in your summary that the branch is ready to land and that `gwt land research-harness` (or `git merge --no-ff research-harness-work` from a clean main checkout, then push) should be run once the other session is done. Merging into a checkout someone else is working in can wreck their uncommitted work.
   - If landing reports a conflict, don't resolve it by discarding the other side; stop and describe it in the summary.
4. Don't touch `ROADMAP.md` or `AGENTS.md`. State in your summary which roadmap lines should change, and the user will have them updated.

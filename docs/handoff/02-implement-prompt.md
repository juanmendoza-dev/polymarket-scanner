# Handoff 02: implement the harness fixes for the weather backtest

You are Agent 2 (Opus, extra high thinking). Agent 1 reviewed the weather backtest and wrote a plan. Your job is to **implement the harness fixes in that plan**, with tests, committed and pushed in small steps. You make **no rule or model changes** unless the user has explicitly approved them in this conversation.

## Context

This repo (`pmscan`) is read-only Polymarket tooling. Its weather edge test asks whether free ECMWF forecasts (via Open-Meteo) beat Polymarket's daily highest-temperature prices.

- `uv run pmscan backtest` runs a frozen rule over past markets.
- `check` and `score` paper trade live.
- Code is in `src/pmscan/weather/`: `rule.py`, `model.py`, `backtest.py`, `forecasts.py`, `prices.py`, `events.py`, `stations.py`, `summary.py`, `commands.py`, `live.py`. Tests are in `tests/weather/` and run offline.

The user wants the backtest made trustworthy **before** they commit to a forecast engine. Later they may run other engines (for example, AI weather models on rented GPUs) through the same harness, so the harness has to be fair and engine-agnostic. **The user has not seen any backtest verdict, and should stay blind until the harness is frozen.**

Read these first, in order:
1. `AGENTS.md` (setup, gotchas, git rules)
2. `docs/handoff/01-review-findings.md` (what's wrong and why; F1-F18)
3. `docs/handoff/02-implementation-plan.md` (**the plan you implement**: steps A0-C6, tests per step, mutation check, user decisions)
4. For background as needed: `docs/superpowers/specs/2026-12-07-weather-edge-test-design.md` and `docs/superpowers/plans/2026-12-07-weather-edge-test.md`

## Hard rules

1. **Harness fixes only.** Leaks, wrong joins, timing, resolution matching, test gaps, reporting and diagnostics are in scope.
   - Don't change which bucket the rule picks on a given city-day, or how its probability is computed. That means: `rule.py` constants; `cost_per_share`, `choose`, `settle`, `sum_ok`; the numbers `model.fit` and `model.bucket_probs` return. A wrapper that returns identical numbers is fine.
   - The one planned sample change is step A3 (removing a hindsight filter). Call it out in your summary.
   - Anything in the plan's "Needs a user decision" list (U1-U8) is out of scope unless the user approves it. Any rule change would be a new, separately named version (v2), fixed before it sees results, never an overwrite of v1.
2. **Stay blind.**
   - Don't run `pmscan backtest` (not even on fixtures through the CLI against real `data/`), `pmscan scan` or `pmscan check` for real.
   - Don't open `data/backtest/*` or `data/paper.csv`.
   - The only command allowed against real data is the offline `uv run pmscan datacheck` you build in step A8, and only if `data/cache/` exists on this machine. It must never compute or print profit, win rate, Brier, log score, bet counts or a verdict.
3. **No downloads.** Don't call Open-Meteo or Polymarket outside tests; tests use `httpx.MockTransport`. The forecast download is large and rate limited and may be running on another machine. Polymarket hosts may be unreachable from this network. That's expected, so don't work around it.
4. **Don't break the existing caches or logs.**
   - The forecast cache layout `data/cache/forecasts/<station>/<run>.json` and the price cache layout stay exactly as they are; the user's PC has a two-day download in that layout.
   - `live.COLUMNS` and the format of `data/paper.csv` stay unchanged.
5. **Read-only forever.** No wallet, no keys, no orders.
6. **Scratch work** goes in your scratchpad directory, not the repo. The mutation check script from the plan lives there too.
7. **Git.**
   - Work on `main` and pull first.
   - Commit and push after each step, in small commits with short, plain messages written like a person would (the plan suggests one per step). No AI attribution lines, no "Co-Authored-By". Commits are signed; don't pass `--no-gpg-sign`. Never force-push.
   - Pushing needs the `juanmendoza-dev` GitHub account (`gh auth status`). If a push fails with 403, tell the user; don't switch accounts or tokens yourself.

## What to do

Follow `docs/handoff/02-implementation-plan.md` step by step, in this order. The plan has the details and the test for each step.

**Tier A, before anyone reads a verdict:**
- A0: `pythonpath = ["src"]` for pytest, plus the AGENTS.md macOS note.
- A1: a golden snapshot test of today's picks. Generate it **before any other change**; it must stay green through every later step.
- A2: new leak tests with an independent clock, realistic resolution times (5-90 minutes after local midnight), boundary days one minute either side of entry, several time zones, and a fallback-run case. Then run the plan's mutation check: every mutation must make the new `test_leaks.py` fail.
- A3: replace the outcome-dependent "closed before day ended" filter with "closed at or before entry". Add the amendment note to the old plan.
- A4: no verdict from an incomplete cache. Split "not downloaded" from "unavailable at source", add coverage by month, and add `--allow-incomplete`.
- A5: event hygiene (requested series slug, dedupe by id, station table).
- A6: record each entry price's age.
- A7: break-even cost curve, results by mid band, a 2×mid bound line, and spread by band from saved books.
- A8: `pmscan datacheck`, a blind data-quality report.

**Tier B, diagnostics below the verdict:**
- B1: sorted and week-block bootstrap, paired score ranges.
- B2: calibration table and log score.
- B3: fit health flags.
- B4: placebo with shuffled forecasts.
- B5: breakdowns by run, unit, source and model cycle.
- B6: log Open-Meteo run availability during `check` (one metadata request; `paper.csv` untouched).

**Tier C, engine seam and provenance:**
- C1: `engines.py` with the `Engine` protocol and a default `EcmwfOpenMeteo` that keeps the cache layout. The harness enforces `available_at <= entry`.
- C2: `common_days` before scoring, so every engine gets the same warm-up, fit history and test days.
- C3: lag-24 engine as a free lead-time sensitivity.
- C4: provenance stamp (commit, engine, rule constants, sample fingerprint).
- C5: GMT and °C guards on new forecast fetches.
- C6: docs.

If you run short of time, stop at the end of a tier, not in the middle of one. Tier A alone is worth landing.

## How to verify

- `uv run pytest -q` is green before every commit. If imports fail on macOS before A0 lands, run `chflags nohidden .venv/lib/python*/site-packages/*.pth`.
- The golden test (A1) never changes. It compares only the bet fields that exist today, so new columns are fine; changed values or a changed set of days are not. If you believe it must change, stop and explain why.
- The mutation check from the plan runs at the end of A2 and again at the end of your work. Every line must show a failure or error in `test_leaks.py`. If C1 moves code, update the patterns so they still hit the same logic, and say so.
- Every new diagnostic has an offline test on synthetic data. The `datacheck` test asserts the report contains none of: profit, Brier, Verdict, win rate, log score.
- If `data/cache/` is on this machine, run `uv run pmscan datacheck` once after A8. Copy the five numbers listed in the plan's "Data checks" section into your summary: early-close days by winning bucket, price-age shares, coverage, resolution sources, and run used. Nothing else from `data/`.

## When you're done

Write a short summary at `docs/handoff/03-implementation-summary.md`, then commit and push it. Repeat its key points in chat. Include:
- what changed, step by step, with commit hashes
- anything you skipped or changed from the plan, and why
- the mutation check output (before and after)
- the `datacheck` numbers, if you ran it, or "no cache on this machine"
- how the sample changed because of A3: the count of days restored, if known
- the open user decisions (U1-U8 from the plan) that still need an answer before the user runs the backtest once and reads the verdict

Update the "Current status" section of `AGENTS.md` to match, keeping it short.

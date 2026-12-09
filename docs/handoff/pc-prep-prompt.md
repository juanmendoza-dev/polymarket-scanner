# PC prep session: get the data ready, stay blind

You are running on the user's **Windows PC**, the machine that holds `data/`. The user is away for about 4 hours and can't answer questions. Do the steps below in order, record what you find, and stop. Don't improvise beyond this file.

## Read first

`AGENTS.md`, `ROADMAP.md`, then `docs/handoff/05-implementation-summary.md` (what the harness now does) and `docs/next-steps.md`.

## Hard rules (the whole point of this session)

1. **Stay blind.** Never run `uv run pmscan backtest` without `--download-only`. Never open `data/backtest/` or `data/paper.csv`. Never print or compute profit, win rate, Brier, log score or a verdict. `pmscan datacheck` is allowed because it shows no results. If a command prints something that looks like a result, stop, don't write it anywhere, and say so in your final report.
2. **Don't change code or tests.** If a test fails, report it with the full output. Don't fix it, don't regenerate `golden_bets.json`, don't loosen a tolerance. Only edit `ROADMAP.md` and `AGENTS.md` (status lines).
3. **Frozen:** `rule.py`, the model, the cache layouts, `paper.csv`. Never delete anything in `data/`.
4. **Decisions that are the user's, not yours:** U2, U3, U6, U7, tagging `harness-v1`, and running the real backtest. Don't make them.
5. **Rate limits.** Open-Meteo allows 10,000 calls a day and 5,000 an hour. If a command exits with code 3 (daily limit), that's expected: record it and move on. Never loop retries, never run a second download in parallel, and never delete or rewrite files in `data/cache/`.
6. **Git:** use `main`. Pushing needs the `juanmendoza-dev` GitHub account (`gh auth status`). If a push returns 403, don't switch accounts or tokens; leave the commit local and say so in the report. Short plain human-sounding commit messages, no AI attribution lines.
7. **Background work:** run long commands in the background and check on them. If the session stops waiting for approval on something, don't work around the permission, note it and continue with what you can.

## Steps

1. `git pull`, then `uv sync`. Run `uv run pytest -q`. **It must be green on Windows.** This tests the Windows and golden-tolerance fixes. Report the count. If anything fails, report the full failure output, skip to step 7, and do not continue to the download.
2. Check what's in `data/`: does `data/cache/` exist, how big is it, how many forecast files per station directory, is `data/paper.csv` present (just whether it exists and its row count; don't open the contents). Is any `pmscan` process already running (a download may have been started earlier)? If one is running, **don't start another**; wait for it or leave it.
3. If the forecast cache is incomplete, run `uv run pmscan backtest --download-only` in the background and monitor it. It resumes where it stopped. Let it run until it finishes, exits with code 3, or about 3 hours have passed, whichever comes first. If a daily limit stops it, that's fine.
4. When the download ends (or is rate limited), run `uv run pmscan datacheck`. It writes `data/datacheck.md`. Copy the numbers into your report, **not results**: early-close days by winning bucket, price-age shares over 1h/3h/6h, coverage by target month, price files with holes and unpriced days by winning bucket, resolution sources by series and month (any `nws-cli`? any series that switched?), forecast run used, the "seriesSlug differs" line (is it "none"?), and the station-not-found / no-station / no-single-winner funnel rows.
5. Optional, only if the PC's network reaches Polymarket and there's time: `uv run pmscan scan` for the second scan (a different time of day from the first, 2026-12-08). It takes about 10 minutes and writes to a new folder in `data/`. Just note that it finished.
6. Update `ROADMAP.md`:
   - tick or annotate Phase 3's cache and datacheck lines (use `[~]` or `[?]` if partial)
   - rewrite "Where we are right now" and "Next actions"
   - add one progress-log row: date, "PC", what ran, whether the download finished, whether the tests were green
   - put the datacheck numbers in the progress log row or a short note under Phase 3
   - leave the verdict line as "not seen yet"
   Commit and push it.
7. Final report, short: test count and result, what `data/` held when you started, whether the download finished and how many calls it made, the datacheck numbers, anything surprising or failing, and whether anything violated the blind rules (it shouldn't). Then stop. Don't start the backtest.

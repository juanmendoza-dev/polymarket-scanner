# AGENTS.md

Read-only Polymarket tools (`pmscan`). Two parts: a scanner that snapshots open markets and ranks which ones a small trader ($20-100 bets) can trade, and a weather edge test (do Open-Meteo/ECMWF forecasts beat Polymarket's daily-high temperature prices?). No API keys, no wallet, no orders. Public endpoints only. Keep it that way.

The README has the full usage and how to read the outputs. Specs and plans are in `docs/superpowers/`.

## Roadmap (keep it current)

`ROADMAP.md` in the repo root is the single place that tracks where the project stands. Read it at the start of every session, and update it before you finish any session that changed the project's state.

- **Update it when:** a step is finished, a decision is made, something new is learned (for example numbers from `pmscan datacheck`, cache size, which machine holds `data/`), something becomes blocked or unblocked, or a handoff prompt or summary is written.
- **How:** tick the checkbox (`[x]` done, `[~]` in progress, `[ ]` not started, `[?]` unknown), edit "Where we are right now" and "Next actions", and add one row to the progress log (date, machine, what happened). Add a row to the decision log for any decision, with the reason. Move finished items into "Done so far".
- **Keep it short and true.** Status only; detail stays in `docs/`. Don't mark something done that you didn't verify, and use `[?]` when you can't tell.
- **Stay blind.** Don't put backtest results or the verdict into the roadmap or any other file until the user has done the unseal step (Phase 3). Record "not seen yet" instead.
- Commit the roadmap update with the work it describes, or on its own with a short plain message, and push.

## Setup

Uses [uv](https://docs.astral.sh/uv/), Python >= 3.11. Works the same on macOS and Windows.

```
uv sync
uv run pytest          # no network needed
uv run pmscan --help
```

Always go through `uv run` so the right environment is used. Don't call `python` or `pip` directly, and don't commit `.venv`.

## Layout

- `src/pmscan/` scanner: `gamma.py`, `clob.py` (API clients), `pipeline.py`, `metrics.py`, `filters.py`, `classify.py`, `report.py`, `cli.py`
- `src/pmscan/weather/` weather edge test: `rule.py` is the betting rule, `backtest.py`, `live.py` (the `check` command), `forecasts.py`, `model.py`, `engines.py` (where forecasts come from), `diagnostics.py` (sections below the verdict), `datacheck.py` (`pmscan datacheck`)
- `config.toml` thresholds for the scanner
- `tests/` pytest, offline, uses recorded fixtures in `tests/fixtures`

## Things that will bite you

- **`data/` is gitignored, so it does not sync between machines.** That includes `data/cache/` (Open-Meteo forecast responses; the full first download takes ~2 days because of the free-tier daily limit), `data/paper.csv` (logged paper picks) and scan output. If you need the cache or paper log on another machine, copy `data/` over by hand. Don't start a second download on a machine that doesn't have the cache without checking with the user first.
- **Don't tune `src/pmscan/weather/rule.py` after seeing backtest results.** The rule was fixed before the results on purpose. A dead result stays dead.
- **`tests/weather/test_golden.py` pins the rule's picks.** The test allows optimizer noise (about 1e-7 across machines) in bias, sigma and probabilities. A failure now means a pick, a day or a value moved by more than noise: the rule's behaviour changed. Don't regenerate it to make it pass.
- **`tests/weather/test_leaks.py` must stay independent of the code it tests.** It writes the 18:00 entry and 8h lead as literals on purpose; don't import them from `rule.py`.
- **Open-Meteo rate limits.** 10,000 calls/day, 5,000/hour. Exit code 3 means the daily limit was hit; rerun after it resets. Leave room for `check` on download days.
- **`pmscan score` only fills `result`, `profit`, `scored_at`.** Never rewrite the logged columns in `data/paper.csv`.
- **`record_fixtures` hits the live API.** Run it only on purpose.
- Tests must stay offline.
- **macOS: "No module named pmscan".** macOS can flag the `.pth` files in `.venv` as hidden, and Python then skips them. Until 2026-12-09 this broke pytest too (every test failed to import); `pythonpath = ["src"]` in `pyproject.toml` now covers pytest. For the CLI, `chflags nohidden .venv/lib/python*/site-packages/*.pth` fixes it, but the flag can come back by itself within seconds, not only after `uv sync` (seen on the Mac, repo under `~/Desktop`). If it does, run `PYTHONPATH=src uv run pmscan ...`.
- **Some networks (e.g. school Wi-Fi) reset connections to `gamma-api.polymarket.com` and `clob.polymarket.com`**, so `pmscan scan` fails with a ConnectError. Open-Meteo and GitHub can still work. Use another network; don't work around it for the user without asking.

## Git

- Remote: `juanmendoza-dev/polymarket-scanner` over HTTPS. Pushing needs the `juanmendoza-dev` GitHub account active (`gh auth status`, `gh auth switch --user juanmendoza-dev`). The other logged-in account has no write access and returns 403.
- Pull before starting work on either machine. Commit and push when you stop.
- Small logical commits, short plain messages written like a person would. No AI attribution lines.
- `.gitattributes` normalises line endings so Mac and Windows don't produce CRLF diffs.

## Windows notes

- Run the same `uv run ...` commands in PowerShell. Activating `.venv` by hand isn't needed.
- Use forward slashes or quoted paths in commands. Paths in code go through `pathlib`.

## Current status

Update this section when direction changes, and keep it short.

- Scanner: done, first run findings are in spec section 17.
- Weather edge test: `backtest`, `check`, `score`, `datacheck` implemented. Harness review and fixes done 2026-12-09 (`docs/handoff/01`-`03`); the early-close filter was replaced (it used hindsight). Second review (04) and its fixes done the same day (`docs/handoff/05-implementation-summary.md`): golden test tolerates optimizer noise, the datacheck test runs on Windows, more leak tests. Nobody has read a verdict yet.
- Unconfirmed: whether the forecast download finished. `data/` isn't on the Mac. PC setup and download: `docs/next-steps.md`; the checks before the unseal are at the end of `docs/handoff/05-implementation-summary.md`.
- Before the one backtest run, on the PC (the checklist at the end of `05-implementation-summary.md`): `uv run pytest` green there (the real test of the Windows fixes), `pmscan datacheck` read (including the "seriesSlug differs" line: if it isn't "none", R3's price-file fallback is needed first), and the user settles U2, U3, U6 and U7 from `docs/handoff/03-implementation-summary.md` (verdict statistics, holdout, NWS CLI days, venue list).
- Open question: which venue the user can trade on (polymarket.com bars US-located traders from trading; Polymarket US lists far fewer weather cities). Write the tradeable city list down before reading per-city numbers.
- Next: on the PC, `pytest`, finish the download, `datacheck`, settle U2, U3, U6 and U7, tag the commit (`harness-v1`), run `pmscan backtest` once and read the verdict. Paper trade with `check` only if it's promising.

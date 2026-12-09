# AGENTS.md

Read-only Polymarket tools (`pmscan`). Two parts: a scanner that snapshots open markets and ranks which ones a small trader ($20-100 bets) can trade, and a weather edge test (do Open-Meteo/ECMWF forecasts beat Polymarket's daily-high temperature prices?). No API keys, no wallet, no orders. Public endpoints only. Keep it that way.

The README has the full usage and how to read the outputs. Specs and plans are in `docs/superpowers/`.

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
- `src/pmscan/weather/` weather edge test: `rule.py` is the betting rule, `backtest.py`, `live.py` (the `check` command), `forecasts.py`, `model.py`
- `config.toml` thresholds for the scanner
- `tests/` pytest, offline, uses recorded fixtures in `tests/fixtures`

## Things that will bite you

- **`data/` is gitignored, so it does not sync between machines.** That includes `data/cache/` (Open-Meteo forecast responses; the full first download takes ~2 days because of the free-tier daily limit), `data/paper.csv` (logged paper picks) and scan output. If you need the cache or paper log on another machine, copy `data/` over by hand. Don't start a second download on a machine that doesn't have the cache without checking with the user first.
- **Don't tune `src/pmscan/weather/rule.py` after seeing backtest results.** The rule was fixed before the results on purpose. A dead result stays dead.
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
- Weather edge test: `backtest`, `check`, `score` all implemented. Verdict depends on finishing the forecast download and running `pmscan backtest`; see `data/backtest/summary.md` where the data exists.
- Unconfirmed as of 2026-12-09: whether the forecast download finished, and what the verdict is. `data/` was not on the Mac. See `docs/next-steps.md` for the checklist.
- Open question: which venue the user can trade on (polymarket.com bars US-located traders from trading; Polymarket US lists far fewer weather cities). Filter any verdict to tradeable cities before acting on it.
- Next: finish the download on whichever machine holds `data/cache/`, read the backtest verdict, then paper trade with `check` only if the verdict is promising.

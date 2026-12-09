# Next steps

Written 2026-12-09 from the Mac, without access to the PC's `data/` folder. Status below is what the repo shows, not what has been confirmed on the PC.

## 1. At the PC: find out where the weather test stands

Updated 2026-12-09 after the harness review (`docs/handoff/01`-`03`). Stay blind until the harness is frozen: don't open `data/backtest/` or `data/paper.csv` yet, even if they exist.

Run these from the repo folder (`git pull` first).

1. Does `data/cache/` exist and how big is it? The full forecast download is about 12,000 calls, so a nearly empty cache means the download didn't get far.
2. If the cache is partial, finish it with `uv run pmscan backtest --download-only` (it resumes). Exit code 3 means the daily limit was hit; rerun after it resets.
3. Run `uv run pmscan datacheck`. It reads only the cache and shows no results. Copy into `AGENTS.md` (or a note for the next agent): early-close days by winning bucket, price-age shares, coverage by month, resolution sources (any `nws-cli`?), forecast run used.
4. Answer the open decisions U1-U8 in `docs/handoff/03-implementation-summary.md`, write the tradeable city list down (step 2), then tag the commit and run `uv run pmscan backtest` once.

Write what you find into the "Current status" section of `AGENTS.md`.

## 2. Check which cities you can actually trade

The backtest covers roughly 50 cities on polymarket.com. Polymarket.com bars people located in the US from trading, and Polymarket US lists only a handful of cities (reported: Austin, Chicago, Los Angeles, Miami, New York, Philadelphia, San Francisco, Seattle; unconfirmed). Before acting on a verdict:

- Open the venue you're allowed to use and note which daily-temperature cities it lists.
- Write that list down before reading any per-city numbers. Then filter `data/backtest/bets.csv` to those cities and look at the result again. A promising overall verdict means little if it comes from cities you can't trade.
- Don't change `src/pmscan/weather/rule.py` to chase this. Filtering which cities you act on is fine; retuning the rule is not.

## 3. Scan again from a network that reaches Polymarket

The school network resets connections to `gamma-api.polymarket.com` and `clob.polymarket.com`, so `pmscan scan` fails there. Home Wi-Fi or a hotspot works. The spec asks for at least two scans at different times of day before trusting the ranking.

## 4. Fallback niche (only if the weather verdict is dead)

The spec's Phase 2 rule: write the hypothesis and the kill criteria before looking at any data for that niche. Fill this in, then commit it before running anything.

- Niche (pick from the shortlist in the newest `summary.md`; first run led with soccer/NHL/NFL and crypto price-target series):
- Outside reference price (where the "true" probability comes from):
- Hypothesis, one sentence:
- Entry rule (exact, no tuning afterwards):
- Cost it must beat (`entry_cost_cents`: half spread + one taker fee):
- Kill criteria (e.g. closing-line value <= 0 after N trades; pick N now):
- Eligibility checked on the venue I can use (yes/no):

If the kill criteria are hit, move to the next shortlist entry. Don't tweak the rule.

# Weather edge test — design

Date: 2026-12-07
Status: draft, waiting for approval.

## Why

Find out whether public forecasts beat Polymarket's daily-temperature prices before risking $30.

## Goals

- Backtest one fixed rule on past markets, using only information that existed at the time.
- Check today's markets with the same logic, against real order books, and log paper picks.

## Non-goals

No orders, wallet or API keys. No intraday or speed trading. No ML. No UI. No always-on recorder.

## Anti-goals

- Hindsight leaking into the backtest.
- Changing the rule after seeing results until it looks good.
- Presenting a backtest profit as money that would have been made.

## Approaches

| Approach | Trade-off |
|---|---|
| **A. Backtest on history** | Answer in days. Past order books are not available. |
| B. Record forward only | Real buy prices, but weeks of waiting. |
| C. Both, with a recorder | Strongest, more to build. |

**Picked: A, plus an on-demand live check** (asked for: "doesn't cheat and checks the present info"). The live check is run by hand, so there is no recorder.

## Verified data (probed 2026-12-07)

- **Past events:** `gamma /events?series_slug=...&closed=true` (100 per page). Chicago goes back to at least 2026-08-28.
- **Outcomes:** closed markets carry `outcomePrices` of `["1","0"]` or `["0","1"]`. Use these, not our own weather readings.
- **Past prices:** `clob /prices-history?market=&startTs=&endTs=&fidelity=60` returns hourly points back to at least 2026-08-28. `interval=max` returns nothing for markets older than about 30 days, so always pass `startTs`/`endTs`.
- **Past forecasts:** `single-runs-api.open-meteo.com/v1/forecast?run=...` returns one specific model run. `ecmwf_ifs025` and `gfs_seamless` work for 2026-08-27 and not for 2026-03-01.
- **Do not use** Open-Meteo's historical-forecast or past ensemble data (stitched from later runs), or `previous_day1` for a daily high (late hours can postdate the entry time).
- Resolution source differs between months (METAR URL vs weather.gov page). The station code is in the URL.

## The rule (fixed before any results)

- **Entry time:** 18:00 city-local on the day before the target day.
- **Forecast:** the latest ECMWF run started at least 8 hours before entry. Daily high = max of its hourly temperatures over the local target day.
- **Probability:** forecast high plus the spread of past errors (actual bucket minus forecast) for that city, using only days resolved before entry. Needs at least 30 past days.
- **Price:** last hourly point at or before entry. Skip the bucket if it is older than 3 hours.
- **Cost:** price + 2c (half of the 4c spread seen in the scan) + the market's taker fee.
- **Pick:** at most one Yes bucket per city-day, the one with the largest probability minus cost, only if that is at least 3c and the price is 5-95c.
- **Stake:** $2.

## Verdict

Report on all test days (every day after the 30-day warm-up):

- bets, win rate, profit, profit per bet
- 95% range for profit per bet, resampling whole dates (cities on one date move together)
- accuracy (Brier score) of our probabilities vs the market's, over all buckets
- the same profit at 4c instead of 2c added cost

| Result | Meaning |
|---|---|
| Range above zero, also positive at 4c | Promising. Paper trade it live. |
| Profit positive, range includes zero | Unclear. Paper trade only, no money. |
| Profit zero or negative | Dead. Do not tune it and rerun. |

A new idea after a dead result gets its own written rule and is judged on dates after it was written.

## Commands

```
uv run pmscan backtest          # downloads (cached), runs the rule, writes data/backtest/summary.md
uv run pmscan check             # today's open weather markets vs live books; appends picks to data/paper.csv
uv run pmscan score             # fills in results for resolved paper picks
```

`check` uses the same probability code, but the real best ask and fillable size. It logs the time, forecast run, ask, fee and probability, and never rewrites a logged pick. Run away from the 18:00 entry time, it records the pick but marks it as not comparable with the backtest.

## Constraints

- Python, same repo and package. Reuse the existing HTTP client and fee math.
- Cache every download under `data/cache/` so reruns are offline and repeatable.
- Tests use recorded fixtures, no network. Must include one that fails if a later forecast run or later price is used.
- Open-Meteo's free tier is rate limited and meant for non-commercial use. Fine for research. Recheck the terms before trading on it.

## Limits of the result

- About 100 days, one autumn. Another season may differ.
- Past prices are not buy prices, and past depth is unknown. Only the live check tests that.
- 2026-12-07 or later is the only data nobody could have looked at.

## Left to the builder

Module layout, station coordinate lookup, local time zones, °C/°F bucket parsing, how past errors are smoothed into probabilities (choose once, before running the backtest).

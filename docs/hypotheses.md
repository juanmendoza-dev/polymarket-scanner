# Hypothesis backlog

Every idea gets an entry here **before** any data is looked at. An entry says why the edge should exist, what it is measured against, the exact entry rule, the cost it has to beat, and when it is dead. If an idea can't fill those in, it isn't ready to test.

Statuses: `idea` (written down), `designed` (rule and kill criteria fixed, nothing run), `tested` (run once, verdict read), `dead`, `promising` (survived the backtest; goes to paper trading, `docs/paper-test-design.md`).

**Trial count** is the number of times the idea was run against data, from the trial log (`data/research/trials.jsonl`, see `docs/research-harness.md`). Every variant counts as a trial, including ones nobody wrote down at the time. The count raises the significance bar for the whole family.

## Stop rule

If three hypotheses die, stop and step back before starting a fourth. Three dead ideas in a row means the way ideas are generated is the problem (wrong venue, wrong market type, costs too high for this stake size), not the ideas themselves. Write down what the three had in common before picking the next one.

## Rules for every entry

- The reason the edge exists has to say who is on the other side and why they haven't already taken it. "The market is wrong" is not a reason.
- The cost is the real buy price: the ask, or the mid plus the assumed half spread, plus the taker fee `rate × p × (1 − p)` at that price. Mid prices alone are never the cost.
- Kill criteria are fixed before data and not changed after. A dead idea stays dead; a changed rule is a new entry with its own id, judged only on data it hasn't seen.
- Kill criteria for H2-H6 below are **proposed, needs the user's approval**. Nothing gets run until they're approved.

## Summary

| id | hypothesis | status | trials |
|---|---|---|---|
| H1 | Day-before ECMWF forecast beats daily-high temperature prices | built, verdict not seen | 0 (one pre-registered run planned) |
| H2 | Prices are slow to react to a new forecast run | idea | 0 |
| H3 | Same-day observed temperatures beat the price | idea | 0 |
| H4 | Resolved prices are miscalibrated in some category / price / time cell | idea | 0 |
| H5 | Polymarket game lines lag sharp sportsbook lines | idea | 0 |
| H6 | Crypto price-target markets misprice against option-implied odds | idea | 0 |

---

## H1. Day-before forecast vs price

- **Hypothesis.** A free ECMWF IFS 0.25° forecast, turned into bucket probabilities with a per-city bias and spread, beats Polymarket's daily-high temperature prices at 18:00 local the day before.
- **Why the edge should exist.** These markets are small (about $45 fillable within 2c at mid prices in the first scan) and many traders price off phone weather apps, which don't publish calibrated bucket probabilities or correct station bias. Why it may already be gone: anyone with the same free data can do this, and bots are known to trade weather markets.
- **Outside reference.** ECMWF IFS 0.25° single runs from Open-Meteo, the run started 8h+ before entry (`src/pmscan/weather/rule.py`).
- **Entry rule (exact, frozen).** `rule.py`: entry 18:00 city-local the day before; probability per bucket from normal(forecast + bias, sigma) fitted on 30+ days resolved before entry; buy the one bucket with the largest probability minus cost if that is at least 3c and the mid is 5-95c; $2 stake; skip city-days whose mids sum outside 0.90-1.10.
- **Cost to beat.** Mid + 2c + taker fee at rate 0.01; stress case mid + 4c. The break-even cost curve is printed next to the verdict.
- **Kill criteria.** The weather spec's verdict table: profit zero or negative → Dead; positive but the 95% range includes zero or it fails at 4c → Unclear (paper only); range above zero and positive at 4c → Promising. About 217 test dates, 1,500-6,000 bets expected (F11).
- **Data needed.** Closed weather events, ECMWF single runs per station (the ~12,000-call cache on the PC), hourly price history at entry. All built.
- **Status.** Built, verdict not seen. Waiting on `datacheck` and decisions U2, U3, U6, U7 (`ROADMAP.md` Phase 3).
- **Trials.** 0 run. One pre-registered run planned (`harness-v1` tag).

## H2. How fast prices react after a new forecast run

- **Hypothesis.** When a new ECMWF run becomes available and moves the forecast probability of a bucket by 5c or more, the Polymarket price takes long enough to follow that a trader entering 10 minutes after availability still gets a price on the old side.
- **Why the edge should exist.** Most traders update when their app updates, which can be hours after the model run is public. Why it may be gone: this is exactly what a weather bot would do first, and it's a speed edge, which the scanner ruled out for crypto. It only survives if nobody is polling these small markets, and H1's verdict says nothing about that.
- **Outside reference.** The new run's bucket probability (same model as H1, fitted on train days only) vs the previous run's.
- **Entry rule.** At `available_at + 10 min` for each 00Z/06Z/12Z/18Z run: for each bucket where `|p_new − p_old| ≥ 0.05`, buy the side the move points to if `p_new − ask ≥ 0.03` (Yes) or `(1 − p_new) − no_ask ≥ 0.03` (No). Hold to resolution. One position per bucket per run.
- **Cost to beat.** The real ask at entry (not a mid) plus the taker fee. The 10-minute delay is part of the cost: it's about what a polling script can actually do.
- **Kill criteria (proposed, needs the user's approval).** Primary measure is closing-line value: the mid 2 hours after entry minus the entry ask, in the bet's direction. Dead if mean CLV ≤ 0 after N = 300 entries, or if profit per bet ≤ 0 after N = 300. Also dead if the median price has already moved more than half way to `p_new` at entry in the first 100 entries (the move is already gone).
- **Data needed.** Run availability times (only knowable by logging Open-Meteo `meta.json` going forward; no history exists), and price history at minute resolution around those times. `prices-history` minute fidelity for closed markets is unverified. Likely needs a forward recorder (Automation stage 1 in `ROADMAP.md`).
- **Status.** idea.
- **Trials.** 0.

## H3. Same-day observed temperatures

- **Hypothesis.** By early afternoon on the target day, the station's observed running maximum plus a station-specific "afternoon rise" distribution predicts the final bucket better than the price does.
- **Why the edge should exist.** It needs per-station climatology of how much the temperature still rises after a given hour, and watching METAR in real time. Why it may be gone: this is the most obvious weather bot of all, and Polymarket already closes buckets during the day once they become impossible (review F2), which removes the easiest version (dead buckets still priced above zero).
- **Outside reference.** METAR observations for the resolution station (Iowa Environmental Mesonet's ASOS archive is free) and the empirical distribution of `final max − running max at hour h`, fitted on train days only.
- **Entry rule.** At 13:00 local on the target day: probability per remaining open bucket from running max + rise distribution, rounded the way the market resolves. Buy the bucket with the largest `prob − ask` if it is at least 0.05. $2 stake while testing.
- **Cost to beat.** Real ask at entry plus taker fee. Intraday spreads may be wider than the day-before 4c; use the recorded book, not a mid.
- **Kill criteria (proposed, needs the user's approval).** Dead if profit per bet ≤ 0 after N = 300 bets, or if mean CLV (mid at 15:00 local minus entry ask) ≤ 0 after N = 300.
- **Data needed.** Historical METAR per station (free), intraday price history around 13:00 local (hourly may be too coarse; needs checking), resolution source per event (METAR vs Wunderground vs NWS CLI, review F7). The station mapping already exists in the weather package.
- **Status.** idea.
- **Trials.** 0.

## H4. Calibration of resolved prices

- **Hypothesis.** Across resolved Polymarket markets, the price at a fixed time before resolution is miscalibrated in at least one cell of (category × price band × time to resolution), for example longshots (5-10c) winning less often than their price says.
- **Why the edge should exist.** Longshot bias is documented in betting markets: people overpay for small chances. Why it may be gone: it is well known, and a cell that looks mispriced may be too thin to trade at $20-100.
- **Outside reference.** None: the reference is the outcome frequency itself. This makes it a family of many tests, one per cell, so it needs a multiple-testing correction.
- **Entry rule.** Cells are fixed before data. Categories from the scanner's `classify.py` (excluding `crypto-shortterm`); price bands 5-10c, 10-20c, 20-50c, 50-80c, 80-95c; time to resolution 1h, 24h, 7d. For a cell flagged on train data, the strategy is: at the given time before resolution, buy the side the miscalibration favours at the ask.
- **Cost to beat.** Ask (or mid + measured half spread for that band) plus taker fee. The fee rate differs by category; read it per market.
- **Kill criteria (proposed, needs the user's approval).** A cell passes only if (1) its win-rate gap survives Benjamini-Hochberg at q = 0.10 over all cells on train data with at least N = 200 markets in the cell, **and** (2) profit after costs is positive with the 95% range above zero on validation data. If no cell passes, H4 is dead. Each cell counts as a trial.
- **Data needed.** Closed markets from Gamma with category and resolution time, and price history at the fixed offsets. Needs a network that reaches Polymarket, and the same price-semantics caveats as review F3 (history may be a last trade, not a mid, when the spread is above 10c).
- **Status.** idea. This is the "calibration study" in `ROADMAP.md`'s research funnel and is the natural first use of the research harness.
- **Trials.** 0.

## H5. Sports: Polymarket game lines vs sharp sportsbooks

From the first scan (scanner spec §17): sports leagues (soccer, NHL, NFL) lead the shortlist on spread and depth.

- **Hypothesis.** Polymarket's moneyline price on soccer, NHL and NFL games lags the de-vigged price at a sharp sportsbook, enough to beat the spread and fee.
- **Why the edge should exist.** Sharp books set prices with professional money; Polymarket's sports traders are more often retail. Why it may be gone: arbitrage between books and Polymarket is easy to automate and probably already done on liquid games. The edge, if any, is in less-watched leagues or hours.
- **Outside reference.** De-vigged sharp-book probability (for example Pinnacle) at the same timestamp.
- **Entry rule.** At 3 hours before start: if `fair_prob − ask ≥ 0.03` on either side, buy that side. One bet per game.
- **Cost to beat.** Ask plus taker fee at the event's fee rate.
- **Kill criteria (proposed, needs the user's approval).** Primary measure: CLV against the sharp book's closing line. Dead if mean CLV ≤ 0 after N = 200 bets, or profit per bet ≤ 0 after N = 400.
- **Data needed.** Timestamped historical sportsbook odds (usually paid; free sources rarely have closing lines with timestamps), Polymarket price history for closed game markets, a game-to-market mapping. Data cost needs the user's decision first.
- **Status.** idea.
- **Trials.** 0.

## H6. Crypto price-target series vs option-implied probability

From the first scan: crypto price-target series (daily and weekly "above $X on date" markets) are near the top of the shortlist. Short-term up/down series (5-minute, hourly) are excluded on purpose: those are speed edges.

- **Hypothesis.** Polymarket's daily "BTC/ETH above $X at time T" prices differ from the probability implied by options or by a lognormal model with current implied volatility by more than costs, mostly in the tails.
- **Why the edge should exist.** Prediction-market traders tend to price tails by feel; option markets price them with volatility. Why it may be gone: crypto attracts quant traders, and the option-implied probability is risk-neutral, not the real-world chance, so a gap is not automatically an edge.
- **Outside reference.** Option-implied digital probability (Deribit) or, as a free fallback, a lognormal with volatility from recent spot returns.
- **Entry rule.** At 24 hours before the target time: for each strike, if `model_prob − ask ≥ 0.04` on either side and the mid is 5-95c, buy that side. At most one strike per series per day (the largest gap).
- **Cost to beat.** Ask plus taker fee. Note the one known market with fee exponent 2 was crypto (scanner spec §17); read the fee schedule per market.
- **Kill criteria (proposed, needs the user's approval).** Dead if profit per bet ≤ 0 after N = 300 bets, or the 95% range (week blocks) includes zero after N = 600.
- **Data needed.** Spot price history (free from exchanges), historical option data for the implied-vol version (usually paid), Polymarket price history for closed price-target markets.
- **Status.** idea.
- **Trials.** 0.

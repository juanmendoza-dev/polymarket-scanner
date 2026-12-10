# Paper test design

How to paper trade a rule after a backtest says "Promising" (or "Unclear" and the user wants to look further). Written before any verdict was seen, so nothing here is tuned to a result. It applies to any hypothesis in `docs/hypotheses.md`; the worked numbers use the weather rule (H1).

The point of a paper test is narrow: check that the rule still finds picks on live data, that the prices it assumed were really there to buy at, and that the backtest's numbers carry over to dates it never saw. It is the last holdout, and the only one that can't be burned by looking.

## 1. Freeze first

Before the first paper pick, write down and commit:

- **The rule version.** The git tag of the code that makes the picks (for weather, `harness-v1` or later). Any change to the rule during the test ends the test. A changed rule is a new test that starts from zero.
- **The measures and kill criteria** (section 5), the planned sample size (section 2) and the end date.
- **What counts as a pick.** For weather: picks logged by `pmscan check` within 60 minutes of 18:00 local (`comparable = true`). Others are logged but not counted.
- **The venue and city list** you can actually trade (U7 in `ROADMAP.md`). Picks outside it are logged but not counted.

Put these in a short file (for example `docs/paper-test-<hypothesis>-<date>.md`), commit it, and don't edit it afterwards. If something has to change, add a dated note below the original text that says what changed and why. Never rewrite the original.

## 2. Sample size from a power calculation

Profit on one bet with stake `S` at all-in price `c` (ask plus fee per share) is `S/c − S` with probability about `c`, and `−S` otherwise. Its standard deviation is

```
σ = S · √((1 − c) / c)
```

To have a power of `1 − β` of seeing the 95% range's lower bound above zero, when the true profit per bet is `δ`:

```
n = DE · ((z₀.₉₇₅ + z₁₋β) · σ / δ)²        z₀.₉₇₅ = 1.96, z₀.₈₀ = 0.84
```

- `DE` is the design effect. Bets on the same date (or week) move together, so they count as fewer than `n` independent bets. Use 2 unless the backtest measured something else.
- `δ = S · e / c`, where `e` is the edge per share after costs. The stake cancels out of `σ / δ`, so `n` doesn't depend on whether you bet $2 or $50.

**Worked example (the weather numbers from review F11).** Stake $2, all-in price 20c, so `σ = 2 · √(0.8 / 0.2) = $4`.
- Check against F11: an edge of 2c per share is `δ = 2 · 0.02 / 0.20 = $0.20` (10% per bet), and `n = (2.80 · 4 / 0.20)² ≈ 3,100` at `DE = 1`. That matches F11's row of "20c, 3,000 bets, 10%".
- For an edge of 3c per share (15% per bet, `δ = $0.30`): `n = (2.80 · 4 / 0.30)² ≈ 1,390` at `DE = 1`, and **about 2,800** at `DE = 2`.

**How long that takes.** Weather picks are at most one per city per day. With `k` tradeable cities and the rule betting on a share `f` of city-days, the test needs `n / (k · f)` days. With the eight cities reported for Polymarket US (unconfirmed) and even `f = 1`, 1,390 bets take about 175 days; realistic `f` is lower. **A paper test can't confirm a small edge on profit alone within weeks.** That's why the primary measure below is closing-line value, and why profit is checked against the backtest's range rather than tested for being above zero.

**Closing-line value needs far fewer bets.** CLV per bet is the price at a fixed later time minus what you paid (section 4). Its spread is a few cents rather than about 40c per share, so with `σ_clv` measured from the first 50 picks, `n_clv = DE · (2.80 · σ_clv / δ_clv)²`. For example `σ_clv = 5c` and `δ_clv = 1c` give `n ≈ 200` at `DE = 1`. Fix `δ_clv` (the smallest CLV worth trading) before the test. Re-estimating `σ_clv` after 50 picks is the only allowed update, and it's written into the freeze file as a dated note.

Set the planned `n` (or end date, whichever comes first) in the freeze file. The test runs until then.

## 3. What to log per pick

Each pick is one row, appended and never edited (as `data/paper.csv` works today). Columns needed:

| group | fields | why |
|---|---|---|
| identity | rule version (git tag/commit), hypothesis id, market slug, bucket/side, venue | ties the pick to the frozen rule |
| times | decision time, book fetch time, forecast run time, run availability time, logged-at | detects slow or late runs (review F4) |
| data age | age of the forecast at entry, age of the newest price used | stale inputs make phantom edges (F3) |
| price | best bid, best ask, mid, all-in cost (ask + fee), fee rate and exponent | the backtest used mid + 2c; paper must show the real ask |
| depth | size available at the best ask, $ fillable within 1c and 2c of the ask | is the intended stake really there |
| would-it-fill | for each intended size ($20, $50, $100): average fill price walking the book, cents of slippage, filled fully yes/no | the backtest can't see depth at all |
| model | probability, edge vs mid + 2c, edge vs real ask | splits "the model was wrong" from "the price wasn't there" |
| close | mid at the closing-line time (section 4), when it was read | for CLV |
| result | outcome, profit at the logged ask, scored-at | filled after resolution only (`pmscan score` rule: never touch the logged columns) |

`pmscan check` today logs `ask`, `fee`, `cost`, `fillable_usd` (within 2c), `stake`, `comparable` and `minutes_from_entry`. It doesn't log the mid, the bid, book fetch time, price age, run availability, walked fills for $20-100, the closing price or the rule version. Adding them is a change to `live.py`, which is frozen, so it would be a named v2 of the logger, built and committed **before** the paper test starts.

## 4. Comparing paper to the backtest

Compare on the same measures, computed the same way:

- **Profit per bet** at the logged ask and at mid + 2c (the backtest's assumption). The gap between the two is the measured cost error, which the backtest could only guess (F1).
- **Pick rate**: picks per city-day. A much lower rate means live prices rarely reach the backtest's edges.
- **Edge distribution**: claimed edge at mid + 2c vs at the real ask.
- **Brier and log score**, ours vs the market's, on all scored city-days (not only picks).
- **Where the paper result falls in the backtest's 95% range** (week blocks). Inside it: consistent. Below it: the backtest was optimistic, and the cost-error comparison above usually says why.

**Closing-line value.** CLV = (mid at the closing-line time − all-in cost paid), in the bet's direction. Positive CLV means the market moved toward you after you bought, which is the usual sign of real information. Fix the closing-line time before the test, and make it a time before the outcome becomes observable. For weather the day-before entry would use 06:00 local on the target day: later than that, the price starts to reflect observed temperatures, which measures the weather, not the forecast. Report mean CLV with a date-clustered range.

## 5. Kill criteria (fixed in the freeze file)

Proposed defaults; the user sets the final ones before starting:

- **Dead** if mean CLV ≤ 0 after `n_clv` picks.
- **Dead** if profit per bet at the logged ask is below the backtest's 95% range lower bound after the planned `n`.
- **Dead** if fewer than half the picks would have filled at $20 within 2c of the logged ask (the edge isn't tradeable at the intended size).
- **Stop for review** (not a verdict) if the rule version, data source or venue changes, or if picks stop for 7+ days.

## 6. No early stopping, no peeking

- Don't look at running profit. `pmscan score` fills results; read them only at the planned end, or at the one pre-planned CLV check after `n_clv` picks.
- The only early stop is operational: the logger broke, the venue changed, or eligibility changed. Not "it's going badly" or "it's going well".
- Checking profit every week and stopping when it looks good makes a false "promising" much more likely, even with no edge at all. If an interim look is wanted, plan it in the freeze file with a stricter bar for that look.

## 7. The live forward period is the final holdout

Every backtest date has been seen by someone by the time paper trading starts: the backtest itself, then any diagnostics, then any discussion. Dates after the freeze file was committed haven't. So:

- Paper results are judged only on picks logged after the freeze commit.
- Nothing learned during the paper test changes the rule being tested. Ideas go into `docs/hypotheses.md` as new entries.
- The trial log (`docs/research-harness.md`) counts the paper test as one trial of its hypothesis.

## 8. The step to small real money

Only if the paper test passes **and** the venue and eligibility are confirmed again (`ROADMAP.md` Phase 0 and Phase 5):

- Same frozen rule, same logging, same kill criteria, rechecked on real fills.
- Caps written down first: stake per bet (start at $20), max open positions, max loss per week, and a total budget you can lose entirely. Hitting any loss cap stops trading until the user reviews.
- Judge fills as well as profit: real fill price vs the logged ask, partial fills, how often the book moved before the order landed.
- Orders are placed by hand. This repo stays read-only; automated orders aren't planned (`ROADMAP.md`, Automation stage 5).

## 9. What paper trading cannot show

- **That the edge is real, quickly.** At realistic pick rates, profit needs months to separate a small edge from luck (section 2). A few good weeks prove nothing.
- **Your own market impact.** Paper orders don't consume liquidity, scare other traders or get front-run. "Would it fill" assumes the book stays put while you trade.
- **Fees and fills as they really happen.** Fee schedules, rounding, minimum sizes and rejected orders only show up with real orders.
- **Behaviour.** Placing real orders on time every day, and not skipping the ugly ones, is harder than logging paper picks.
- **Regime changes.** A passing test covers the season it ran in. Weather in winter, a new bot entering, or a fee change can end the edge afterwards.
- **Whether you're allowed to trade it.** Eligibility is a separate check (Phase 0).

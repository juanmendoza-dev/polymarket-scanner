# Research harness

`src/pmscan/research/`. A strategy is one function, and the things that keep us from fooling ourselves are built into the harness rather than left to discipline. It's a skeleton: it runs on synthetic data only, and there are no data adapters yet.

## What it protects against

| problem | what the harness does | where |
|---|---|---|
| Lookahead | The strategy only sees a `View` at time `t`. Asking for data after `t` raises `LookaheadError`. Data stamped exactly at `t` counts as known. | `strategy.py` |
| Reading the outcome early | `view.outcome(m)` raises until market `m` has resolved. Past resolved outcomes are readable (for fitting, as the weather rule does). Bets are settled only after every decision is made. | `strategy.py`, `harness.py` |
| Free trades | Every fill pays mid + added cost + taker fee, using the same formula as the weather rule's `cost_per_share`. A break-even curve shows how much the result depends on the assumed cost. | `harness.py` |
| Luck that looks like skill | Bootstrap ranges that resample whole dates and whole weeks (the weather package's own functions), a one-sided p-value, and a bar that rises with the number of trials. | `harness.py`, `trials.py` |
| Forgetting how many things were tried | Every `run` appends a trial to `data/research/trials.jsonl`, and there's no way to opt out. Each line carries the hash of the one before it, so editing, deleting or reordering earlier lines is detected. Changing or dropping the newest lines isn't detectable from the file alone (see below). | `trials.py` |
| Tuning on the final test | Holdout dates never reach a strategy. Only the user unlocks them, and every access is logged. | `holdout.py` |
| A harness that makes money from noise | A placebo run with the signals shuffled within each date (seed 0). It should lose about the costs. | `harness.py` |

## Writing a strategy

```python
from pmscan.research.strategy import Order

def cheap_forecast(view):
    for m in view.open_markets():                 # listed, unresolved, in this run's split
        if m.decide_at != view.t:
            continue
        q = view.quote(m.market_id)                # latest quote at or before t
        f = view.signals(m.market_id, "forecast")  # outside information, up to t
        if q and f and f[-1].value - view.costs.per_share(q.mid) >= 0.03:
            yield Order(m.market_id, "yes", 2.0)   # size is dollars staked
```

- Anything the strategy uses as outside information (a forecast, an observation, another venue's price) should arrive as a `Signal`. The placebo shuffles signals, so information hidden anywhere else isn't tested by it.
- `view.resolved()` gives every outcome known by `t`, for fitting.
- Give a class `name` and `params` attributes and they're recorded in the trial log. A plain function is logged under its name.
- Keep state on the strategy object, not in a closure. The harness deep-copies the strategy before the real pass and the placebo pass, so object state starts fresh each time. State in a closure is shared between the two passes.
- Running it: `run(strategy, dataset, hypothesis="H4.longshot", split="train", sealed=SealedSplit(), registry=TrialRegistry())` returns a `Report`. `report.lines()` gives a markdown table.

`synthetic.py` has a test world (`make_world`, with a planted edge you can switch on) and two example strategies.

## Splits, the holdout and the trial log

- **The split** is fixed once with `fix_split(SplitSpec(...))` and stored in `data/research/split.json`. A date is holdout if it's on or after `holdout_from` or falls in every Nth week. Otherwise it's validation if it's on or after `validation_from`, and train before that. Writing a different split later raises an error.
- **Search** runs on `split="train"`. A `"validation"` run also sees the train dates as history, but bets only on validation dates. `"holdout"` is refused by both `run` and the trial log.
- **The holdout** is unlocked only by the user creating `data/research/UNLOCK_HOLDOUT` by hand. Its text is copied into the log, so write why. `SealedSplit.holdout_days()` raises without the file. Every call, allowed or refused, is appended to `data/research/holdout_access.jsonl`. A second allowed use works but is flagged "holdout already used once". There's deliberately no `run` on the holdout yet: the one final test of a candidate should be written together with the user when there is a candidate.
- **The trial log**: one line per run, with the id, hypothesis, family, UTC time, git commit and dirty flag, strategy name and params, split, sample fingerprint, costs, bet count and headline numbers. `registry.count("H4")` gives the trials so far in a family (the id up to the first dot). The hash chain catches changes to earlier lines, but nothing in the file can show that the last few lines were changed or deleted, which is exactly what deleting a run you didn't like would look like. To cover that, copy the log somewhere else from time to time, or write its last line's hash into a commit.
- **The bar**: `significance_bar(n)` is Bonferroni: each trial's one-sided p must be at or below `alpha / n`. It assumes nothing about how the trials relate, and it's conservative when they're variants of one idea. For a study of many separate cells (H4), use `benjamini_hochberg(pvalues, q)`, which controls the share of false passes when the tests are independent or positively related.

## Choices worth knowing

- **The placebo shuffles signals, not outcomes.** With a fixed stake, shuffling outcomes within a date makes every market win at about that date's average rate, so buying cheap contracts "wins". Buying Yes on every market, at prices spread evenly over 20-80c with 2c added cost and the fee, would make about +9% per dollar staked against shuffled outcomes. That would test whether the market is calibrated within the day, not whether the strategy's information is real. The weather prototype shuffles forecasts for the same reason.
- **A strategy that reads no signals gets a placebo identical to its real run**, and the report says it's "not informative". That applies to price-only ideas, including most of H4 and momentum. Those need a different control (for example, the same rule on a shifted entry time), which isn't built.
- **The cost curve re-prices the same picks** at each added cost. The weather curve redoes the picks instead. Re-pricing answers "what if the real spread was wider for these trades". A strategy that changes its picks with cost would need a full rerun per cost.
- **The p-value is a normal approximation** from the week-block range: `se = (hi − lo) / 3.92`. It's rough, but it lets the trial count set the bar.
- Data at exactly `t` counts as known, everywhere. The weather fit uses `resolved_at < entry`, which is stricter by one tick. Real data should be stamped with when it became available, not when it was about.

## What it deliberately doesn't do

- **No data adapters and no real data.** Nothing reads `data/cache/`, `data/backtest/` or `data/paper.csv`. The only paths it touches are `data/research/trials.jsonl`, `split.json`, `UNLOCK_HOLDOUT` and `holdout_access.jsonl`.
- No downloads, no network, no scheduler, no CLI command.
- No order placement, keys or wallet. Read-only, as the rest of the repo.
- No depth or fill modelling: every order fills in full at mid + added cost. Partial fills need recorded books (paper test design, section 3).
- Orders on markets that never resolve (voided, or missing from the data) aren't settled. They're counted as "unsettled" in the report and trial log rather than dropped silently.
- The `View` guards lookahead through its methods. It doesn't stop a strategy from reaching into private attributes such as `view._data`. That's enough for honest code with accidental leaks. Code written by an agent searching for strategies (Automation stage 4) would need a stricter boundary, for example handing it only data already cut at `t`.
- Not wired to the weather backtest. H1 keeps its own frozen harness.

## Next step (for the user)

Write the first data adapter: historical resolved markets into a `Dataset` (markets with their target date and decision time, price history as `Quote`s, outcomes with `resolved_at`). That's the input H4's calibration study needs. It needs a network that reaches Polymarket (not school Wi-Fi), and some decisions first:

1. Fix the split for that data (`fix_split`) **before** anything looks at it, and write it in the decision log.
2. Approve H4's kill criteria in `docs/hypotheses.md`.
3. Decide what a "decision time" is for each market type (for example, 24h before resolution).

Price-history caveats from review F3 apply: a history point may be a last trade, not a mid, when the spread is above 10c, and points can be hours old. The adapter should keep each quote's real timestamp so the `View` can enforce it.

# Research harness

`src/pmscan/research/`. A strategy is one function, and the things that keep us from fooling ourselves are built into the harness rather than left to discipline. It's a skeleton: it runs on synthetic data only, and there are no data adapters yet.

## What it protects against

| problem | what the harness does | where |
|---|---|---|
| Lookahead | The strategy only sees a `View` at time `t`. Asking for data after `t` raises `LookaheadError`. Data stamped exactly at `t` counts as known. | `strategy.py` |
| Reading the outcome early | `view.outcome(m)` raises until market `m` has resolved. Past resolved outcomes are readable (for fitting, as the weather rule does). Bets are settled only after every decision is made. | `strategy.py`, `harness.py` |
| Changing an order after the fact | Only `Order` objects are accepted; `market_id` and `side` must be plain `str`, not a subclass. Each order is copied into plain values when it's committed, and settlement reads only the copy, so a strategy that keeps its orders and edits them later changes nothing. In a fresh interpreter, each decision's fills are sent to the main process as soon as they're made, and the main process builds the pass, so a strategy can't rewrite earlier fills either. Sizes must be finite dollars above 0. | `passes.py` |
| Fills at old prices | An order whose latest quote is older than `max_quote_age` (default 90 minutes) isn't filled. It's counted as stale in the report and the trial log, and the report gives the median and max quote age of the fills. A family's `max_quote_age` is fixed by its first trial. | `passes.py`, `trials.py` |
| Free trades | Every fill pays mid + added cost + taker fee, using the same formula as the weather rule's `cost_per_share`. A fill costing $1 or more is refused, and quotes must be strictly between 0 and 1. A break-even curve shows how much the result depends on the assumed cost. | `passes.py`, `strategy.py`, `harness.py` |
| State carried between passes or trials | Each pass (real and placebo) runs in a fresh interpreter, so module globals, class attributes and closures start clean in every pass and every trial. Every fresh interpreter uses the same hash seed, so a set of ids iterates in the same order in both passes and in every trial. | `passes.py` |
| A strategy bringing its own data | A strategy that holds a `Dataset` or an `Outcome` (built with the caller's data, say) is refused before the trial starts, in both modes. Data reaches a strategy only through the `View`. | `passes.py` |
| Luck that looks like skill | Bootstrap ranges that resample whole dates and whole weeks (the weather package's own functions), a one-sided p-value that is the larger of a t on week totals and a simulation of no-edge bets (so lopsided payoffs such as favourites are judged fairly), no p-value at all below 8 weeks, and a bar that rises with the number of trials. | `harness.py`, `trials.py` |
| Forgetting how many things were tried | Every `run` writes a start line to the trial log before the strategy sees any data, so a run that raises, is interrupted or is killed still counts. The log is hash-chained, locked against parallel writers, and lives in the repo's `data/research/` wherever Python is started. Hypothesis ids have one spelling (no leading zeros), and alpha is fixed. | `trials.py`, `harness.py` |
| Tuning on the final test | Holdout dates never reach a strategy. Adapters load data through `visible()`, so holdout rows are never in memory during a search; that, not the fresh interpreter, is what keeps them out of the process. Only the user unlocks the holdout, with a note saying why, and every access goes into a hash-chained log. A family can't move to a different split, quote age limit or cost after it has searched. | `holdout.py`, `trials.py` |
| A harness that makes money from noise | A placebo run with the signals shuffled within each date (seed 0). It should lose about the costs. A placebo that can't be trusted is flagged, and the run then doesn't pass. | `harness.py` |
| Inputs that make numbers silently wrong | `Dataset` refuses datetimes without a time zone, repeated market ids, more than one outcome per market, and rows for markets that aren't in the data. | `strategy.py` |

## Writing a strategy

```python
# my_strategies.py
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

```python
# run_it.py
from pmscan.research.harness import run
from my_strategies import cheap_forecast

if __name__ == "__main__":
    report = run(cheap_forecast, dataset, hypothesis="H4.longshot", split="train")
    print("\n".join(report.lines()))
```

- **Put strategies in a `.py` module, and guard scripts with `if __name__ == "__main__":`.** Each pass runs in a freshly started interpreter (`multiprocessing` spawn), which imports the strategy by name. A closure, a lambda, or a function defined inside another function can't be sent there: `run` refuses it with a `TypeError` before the trial starts. A strategy defined in a notebook, or in code piped into `python`, can't be imported by the fresh interpreter either; import it from a module instead.
- **State** can live anywhere: on the object, in a class attribute, or in a module global. Every pass starts from a fresh copy of the object, in a fresh interpreter, so nothing carries from the real pass to the placebo or from one trial to the next. The caller's object is never the one that runs.
- **Don't build a strategy with data.** A strategy that holds a `Dataset` or an `Outcome` anywhere inside it (`Calibrated(history=data)`, say) is refused with a `TypeError` before the trial starts: it would carry every row it was given, holdout rows included, into the run. Fit on `view.resolved()` during the run instead. The check looks at everything that gets pickled. It can't see a module global (a strategy module that loads data when it's imported brings that data into the pass), or plain values copied out of the data (a dict of market id to outcome); don't do either.
- **Hash seed**: every fresh interpreter starts with `PYTHONHASHSEED=0` (`HASH_SEED`, recorded in the trial as `hash_seed`), so iterating a set or a dict of strings gives the same order in the real pass, the placebo and every trial. The variable is set only while the passes start, and put back after.
- `isolate=False` runs both passes in this process instead, each with a deep copy of the strategy. It exists for tests that watch a strategy through a closure. Module and class state then carry over, the strategy can reach the pass's list of fills and change it, and the report and the trial line both say `isolated: false`. Before the trial starts, a dry run pickles the strategy, looking into what closures captured too, and refuses a `Dataset` or `Outcome`. Anything else that can't be pickled (a lock, say) is ignored there, and the check stops at it.
- Anything the strategy uses as outside information (a forecast, an observation, another venue's price) should arrive as a `Signal`. The placebo shuffles signals, so information hidden anywhere else isn't tested by it.
- `view.resolved()` gives every outcome known by `t`, for fitting.
- Give a class `name` and `params` attributes and they're recorded in the trial log. A plain function is logged under its name. The log also records a hash of the strategy's source (its function or class), so two strategies with the same name and params can be told apart.
- Return `Order` objects, nothing else. Sizes are dollars, a finite number above 0.
- `run(strategy, dataset, hypothesis="H4.longshot", split="train")` returns a `Report`; `report.lines()` gives a markdown table. `sealed` and `registry` default to the repo's `data/research/` files. Pass others only in tests: the report and the trial line then show the paths, and the trial isn't in the real count. Other arguments: `costs`, `max_quote_age` (a `timedelta`), `isolate`. Both `costs` and `max_quote_age` are recorded in the trial and fixed for the family by its first trial; the report has a "settings fixed for this family" row when either isn't the default.
- A fresh interpreter adds about a second per run (both passes start at once).
- An error raised in a fresh interpreter comes back with that pass's traceback attached as a note. One that can't be rebuilt in the main process (its `__init__` wants other arguments, say) arrives as a `ChildProcessError` that names the pass and the original error. When one pass fails, the other is stopped. The trial counts either way.

`synthetic.py` has a test world (`make_world`, with a planted edge you can switch on) and two example strategies.

## Splits, the holdout and the trial log

- **The split** is fixed once with `fix_split(SplitSpec(...))` and stored in `data/research/split.json`. A date is holdout if it's on or after `holdout_from` or falls in every Nth week. A split without a holdout is refused. A date within `embargo_days` of a holdout date is **embargo**: neither train nor validation, so neighbouring dates that share the holdout's weather, or markets that trade during a holdout week, don't leak into the search. `embargo_days` defaults to 0; the real value is the user's choice (see "Next step"). `fix_split` warns (`EmbargoWarning`) when holdout weeks are interleaved with search weeks and `embargo_days` is 0. Otherwise a date is validation if it's on or after `validation_from`, and train before that. Writing a different split later raises an error.
- **Loading data**: adapters must build their `Dataset` through `SealedSplit().visible(dataset)`, which drops holdout and embargo dates. `run` cuts the data itself too, but a `Dataset` that holds holdout rows can still be plotted or summarised by the caller before `run` is called.
- **Every trial records the split's hash, `max_quote_age` and costs.** The trial log refuses, inside its lock, a run where any of them differs from what its family's earlier trials used, so moving the holdout after searching can't go unnoticed (even if `split.json` is deleted and rewritten), and widening the quote age limit after a run with many stale orders can't let already-moved prices fill. An earlier trial without the field (an older log) isn't compared. `append` writes no split hash or quote age, so it can't add a trial to a family the harness has run.
- **Search** runs on `split="train"`. A `"validation"` run also sees the train dates as history, but bets only on validation dates. `"holdout"` is refused by both `run` and the trial log.
- **The holdout** is unlocked only by the user creating `data/research/UNLOCK_HOLDOUT` by hand and writing in it why; an empty file is refused. Its text is copied into the access log. `SealedSplit.holdout_days()` raises without it. Every call, allowed or refused, is appended to `data/research/holdout_access.jsonl`, which is hash-chained like the trial log: removing or editing an earlier access (the one that would flag a reuse, say) is detected. Deleting the whole file isn't; keeping a copy of it somewhere else from time to time covers that. A second allowed use works but is flagged "holdout already used once". There's deliberately no `run` on the holdout yet: the one final test of a candidate should be written together with the user when there is a candidate.
- **The trial log** (`data/research/trials.jsonl`): `run` writes a start line before the strategy sees any data, and a finish line when it ends, with the numbers or with `raised: <ExceptionType>`. A start line with no finish line (status `started`) is a run that was killed. Every trial that started counts toward its family. `registry.trials()` merges the two lines into one record per trial. Each trial records the id, hypothesis, family, UTC time, git commit and dirty flag, strategy name, params and source hash, split, split hash and split path, sample fingerprint, costs, alpha, placebo seed, `max_quote_age` (seconds), whether it was isolated, the hash seed of the passes, the p-value simulation's settings, the log's path, bet count and headline numbers. The source hash covers only the strategy's own function or class: helpers elsewhere in its module, and code outside the repo, aren't in it.
- **Family ids** look like `H4` or `H4.longshot.v2`: `H`, a number without leading zeros (`H04` is refused, so it can't become a family apart from `H4`; `H0` is fine), then dot-separated parts in lowercase ASCII letters, digits, `_` or `-`. Anything else is refused, because a different spelling would start a family of its own. `registry.count("H4")` gives the trials so far in a family.
- **The hash chain** catches changes to earlier lines made by hand, or by a tool that doesn't recompute the hashes. It has no secret: a tool that rewrites the file and recomputes every hash passes `verify()`, and changing or dropping the newest lines leaves nothing in the file to see. That is exactly what deleting a run you didn't like would look like. `registry.head()` gives the last line's hash; writing it somewhere else from time to time (a commit message, say) is what makes those changes visible.
- **Parallel writers**: reads and appends hold an OS lock on a side file (`trials.jsonl.lock`), so several search workers can share one log. The OS drops the lock when its process dies, so a killed writer never blocks the next. A line cut off by a crash makes every read raise `RegistryError` naming the line.
- **The bar**: `significance_bar(n)` is Bonferroni: a trial's one-sided p must be at or below `ALPHA / n`, with `ALPHA = 0.05` fixed. It assumes nothing about how the trials relate, and it's conservative when they're variants of one idea. The bar printed in a report uses the family's count when that trial ran. **A family's best is judged by `registry.passes(trial_id)`**, which uses the family's count now, later trials included. A validation run counts in the same family as the train runs, so it's judged against every trial of that family, train ones included: conservative, not a leak. For a study of many separate cells (H4), use `benjamini_hochberg(pvalues, q)`, which controls the share of false passes when the tests are independent or positively related. A cell with no p-value (NaN, for example no bets) never passes, but still counts as one of the tests. Numpy floats are accepted as p-values.

## The numbers in the report

- **Bets, unsettled, stale, never offered.** Orders on markets that never resolve aren't settled: they're counted as unsettled. Orders at a stale quote aren't filled: they're counted as stale. Bettable markets that resolved at or before their own decision time were never offered to the strategy: they're counted as never offered. If early resolution goes with one side (a "by date" market resolves early when Yes happens), those markets would otherwise vanish and the sample would lean to the other side.
- **The p-value** (`p_value`) is the larger of two one-sided p-values, both shown in the report:
  - **t on week totals** (`one_sided_p`): a cluster-robust t on ISO-week totals with G − 1 degrees of freedom. With T_g the profit and n_g the bets in week g, N the bets and G the weeks: mean = ΣT_g / N and se = sqrt(G / (G − 1) · Σ(T_g − mean · n_g)²) / N. It allows for bets in one week moving together. On its own it is too optimistic for lopsided payoffs: buying a favourite at 95c (+5c most of the time, −$1 now and then) with no edge passed p ≤ 0.005 about three times as often as it should.
  - **simulated** (`simulated_p`): no-edge samples in which each bet wins with probability equal to its cost per share, independently, so its expected profit is exactly 0. p is the share of samples whose t (the same statistic) is at least the observed one. Samples are drawn until 50 of them reach it (then p = 50 / samples drawn), up to 20,000 (`SIM_DRAWS`; then p = (reached + 1) / 20,000). That is Besag and Clifford's sequential Monte Carlo p-value: it holds its error rate and is quick when p is large. It's seeded, so a run gives the same p every time, and it can't go below 1 / 20,000 = 0.00005. A family past 1,000 trials (Bonferroni bar 0.05 / 1,000) therefore can't pass; raise `SIM_DRAWS` if that's ever needed.
  - On no-edge bets the false-pass rate is close to nominal at fair prices (about 5% at p ≤ 0.05 for 50c bets) and below it at 5c and 95c, where the payoffs are lumpy and exact levels can't be hit. That's the size of the test, not its power; power against a real edge hasn't been measured.
  - With bets in fewer than 8 weeks (`MIN_WEEKS`) there is no p-value: the report says "too few weeks to judge" and the run can't pass. A validation or holdout period therefore needs at least 8 weeks with bets to be judged at all. If every bet has the same profit, the t has no spread and there is no p-value either.
- Both bootstrap ranges (whole dates and whole weeks resampled) are still reported, for the size of the uncertainty.
- Profit is given per bet and per dollar staked; the second compares strategies with different stake sizes fairly.

## The placebo

- **It shuffles signals, not outcomes.** With a fixed stake, shuffling outcomes within a date makes every market win at about that date's average rate, so buying cheap contracts "wins". Buying Yes on every market, at prices spread evenly over 20-80c with 2c added cost and the fee, would make about +9% per dollar staked against shuffled outcomes. That would test whether the market is calibrated within the day, not whether the strategy's information is real. The weather prototype shuffles forecasts for the same reason.
- **"Not informative"** means the placebo made exactly the same bets as the real run. That happens when the strategy reads no signals (price-only ideas, including most of H4 and momentum), and also when shuffling changes nothing: a signal with one value for every market of a date (a city-wide forecast copied to each bucket), or one market per date. Those need a different control (for example, the same rule at a shifted entry time), which isn't built.
- **Flagged as broken**, and the run then doesn't pass: the placebo made no bets while the real run did, or the strategy read no signals but the placebo's bets differ anyway. Both mean state carried from one pass to the other, or the strategy isn't deterministic.
- **A losing placebo is not proof the signal is clean.** It shows the harness doesn't make money from shuffled information. It can't catch a leak carried *in* a signal (an outcome stamped too early by an adapter): that shows up as real wins with a losing placebo, which looks exactly like an edge. The placebo is one draw (seed 0), grouped by date and signal name only. With real data that mixes cities and scales (a New York forecast moved onto a Miami bucket), so a placebo can lose far more than the costs and still look reassuring.

## Other choices worth knowing

- **The cost curve re-prices the same picks** at each added cost. The weather curve redoes the picks instead. Re-pricing answers "what if the real spread was wider for these trades". A strategy that changes its picks with cost would need a full rerun per cost.
- Data at exactly `t` counts as known, everywhere. The weather fit uses `resolved_at < entry`, which is stricter by one tick. Real data should be stamped with when it became available, not when it was about.
- `max_quote_age` defaults to 90 minutes. That's a placeholder until real price history shows how old quotes are at typical decision times; the user sets the real value. A family keeps the value of its first trial, so pick it before a family's first run.

## What it deliberately doesn't do

- **No data adapters and no real data.** Nothing reads `data/cache/`, `data/backtest/` or `data/paper.csv`. The only paths it touches are `data/research/trials.jsonl`, `split.json`, `UNLOCK_HOLDOUT`, `holdout_access.jsonl` and their `.lock` side files.
- No downloads, no network, no scheduler, no CLI command.
- No order placement, keys or wallet. Read-only, as the rest of the repo.
- No depth or fill modelling: every order fills in full at mid + added cost. Partial fills need recorded books (paper test design, section 3).
- Functions such as `passes.decide`, `harness._settle` and `cost_curve` can be imported and called directly. Nothing they produce is logged, so results from them don't count; only `run` counts.
- The `View` guards lookahead through its methods. It doesn't stop a strategy from reaching into private attributes such as `view._data`, which holds the outcomes of the run's own markets. That is deliberate cheating, not a mistake the harness can catch. What the harness sends a fresh interpreter is only the run's split (train, or train and validation), never holdout rows, and `run` drops its own reference to the full data before any strategy code runs (a `name` property, `__getstate__` while pickling, the passes). The caller's frame still holds whatever the caller loaded, and strategy code in this process (`__getstate__`, or a pass with `isolate=False`) could walk the stack to it. **Loading through `SealedSplit.visible()` is what keeps holdout rows out of the process**, not the fresh interpreter.
- In a fresh interpreter the strategy could also tamper with the pass's own code (patch `View` or `fill`) or send made-up messages to the main process, which trusts the fills it receives. Like reading `view._data`, that is deliberate cheating. Nothing stops a strategy from creating the unlock file itself either; that's for the user to watch.
- Not wired to the weather backtest. H1 keeps its own frozen harness.

## Next step (for the user)

Write the first data adapter: historical resolved markets into a `Dataset` (markets with their target date and decision time, price history as `Quote`s, outcomes with `resolved_at`), loaded through `SealedSplit().visible()`. That's the input H4's calibration study needs. It needs a network that reaches Polymarket (not school Wi-Fi), and some decisions first:

1. **The holdout shape**, before the first `fix_split` on real data: one block at the end (simple, no leakage between neighbours, but one season only), or every Nth week with `embargo_days` (spread across seasons, but each holdout week costs about two more weeks of data). Either way the holdout and validation periods need at least 8 weeks with bets to be judged. Write the choice in the decision log.
2. **`max_quote_age`**: keep 90 minutes or set another value once the price history's gaps are known. It's fixed per family by the family's first trial, so set it before the first real H4 run. The same goes for `costs`.
3. Approve H4's kill criteria in `docs/hypotheses.md`.
4. Decide what a "decision time" is for each market type (for example, 24h before the scheduled end). `decide_at` must come from the end date known in advance, never from the actual resolution time.

Price-history caveats from review F3 apply: a history point may be a last trade, not a mid, when the spread is above 10c, and points can be hours old. The adapter should keep each quote's real timestamp so the `View` can enforce it, and stamp every datetime in UTC.

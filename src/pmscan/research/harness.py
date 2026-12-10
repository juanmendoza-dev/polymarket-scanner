"""Run a strategy through the harness: time-gated views, costs, settlement after commit, honest statistics, and a
trial logged every time.

What `run` does, in order:
1. Takes the run's dates from the sealed split (train, or validation with train as history). Holdout dates never
   enter the data the strategy sees.
2. At each decision time, builds a fresh View at t and asks the strategy for orders. Orders are filled at the latest
   quote at or before t, plus the added cost and taker fee. An order whose latest quote is older than
   `max_quote_age` isn't filled and is counted as stale.
3. Only after every decision is made, settles the fills against the outcomes.
4. Reports profit per bet, a date-clustered and a week-block bootstrap range (the weather package's), a placebo
   with the signals shuffled within each date, a break-even added cost curve, and the trial count.
5. Logs the trial: a start line before the strategy sees any data, and a finish line with the result, or with the
   exception that ended the run. There is no way to run without logging, and a run that fails still counts.
"""

import copy
import hashlib
import json
import math
import random
import statistics
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from scipy.stats import norm

from pmscan.research.holdout import SealedSplit
from pmscan.research.strategy import Costs, Dataset, Order, OrderError, Strategy, View
from pmscan.research.trials import DONE, Bar, TrialRegistry, significance_bar
from pmscan.weather.diagnostics import CURVE_COSTS, break_even
from pmscan.weather.rule import cost_per_share, settle
from pmscan.weather.summary import block_bootstrap_range, bootstrap_range

PLACEBO_SEED = 0
SIDES = ("yes", "no")
MAX_QUOTE_AGE = timedelta(minutes=90)  # an order whose latest quote is older than this isn't filled


def fingerprint(data: Dataset) -> str:
    """Hash of every market, quote, signal and outcome in the sample, so two trials can be checked for using the
    same data."""
    rows = sorted(
        [("m", m.market_id, m.day.isoformat(), m.decide_at.isoformat()) for m in data.markets]
        + [("q", q.market_id, q.ts.isoformat(), q.mid) for q in data.quotes]
        + [("s", s.market_id, s.name, s.ts.isoformat(), s.value) for s in data.signals]
        + [("o", o.market_id, o.resolved_at.isoformat(), o.won) for o in data.outcomes]
    )
    return hashlib.sha256(json.dumps(rows).encode("utf-8")).hexdigest()[:16]


def shuffle_signals(data: Dataset, seed: int = PLACEBO_SEED) -> Dataset:
    """The placebo world: each signal's value moves to another market of the same date and signal name. Prices,
    outcomes and every timestamp stay where they were, so only the information in the signals is destroyed.

    Signals, not outcomes: shuffling outcomes within a date breaks the price-outcome link too, and with a fixed
    stake a strategy that buys cheap contracts then "wins" (every market wins at about the date's average rate)."""
    groups: dict[tuple, list[int]] = defaultdict(list)
    for i, s in enumerate(data.signals):
        groups[(data.by_id[s.market_id].day, s.name)].append(i)
    rng = random.Random(seed)
    out = list(data.signals)
    for key in sorted(groups):
        idx = sorted(groups[key], key=lambda i: (data.signals[i].market_id, data.signals[i].ts))
        values = [data.signals[i].value for i in idx]
        rng.shuffle(values)
        for i, v in zip(idx, values):
            out[i] = replace(data.signals[i], value=v)
    return Dataset(data.markets, data.quotes, out, data.outcomes)


@dataclass(frozen=True)
class Fill:
    """A committed order, copied into plain values when it was made. Settlement reads only this, never the
    strategy's Order object, which the strategy still holds and could change."""

    market_id: str
    side: str
    size: float  # dollars staked
    t: datetime  # the decision time
    mid: float  # mid of the side bought
    quote_age_min: float


def _fill(order: Order, view: View, open_ids: set[str], max_quote_age: timedelta) -> Fill | None:
    """The fill for one order, or None if its latest quote is older than max_quote_age (stale: not filled)."""
    if type(order) is not Order:
        raise OrderError(f"a strategy must return Order objects, got {type(order).__name__}")
    market_id, side, size = order.market_id, order.side, order.size  # read once, here
    if type(market_id) is not str or market_id not in open_ids:
        raise OrderError(f"{market_id!r} isn't open for betting at {view.t} in this split")
    if type(side) is not str or side not in SIDES:
        raise OrderError(f"side must be one of {SIDES}, got {side!r}")
    if isinstance(size, bool) or not isinstance(size, (int, float)) or not (math.isfinite(size) and size > 0):
        raise OrderError(f"size must be a finite number of dollars above 0, got {size!r}")
    q = view.quote(market_id)
    if q is None:
        raise OrderError(f"{market_id} has no quote at or before {view.t}")
    age = view.t - q.ts
    if age > max_quote_age:
        return None
    mid = q.mid if side == "yes" else 1 - q.mid
    return Fill(market_id, side, float(size), view.t, mid, age.total_seconds() / 60)


@dataclass(frozen=True)
class Pass:
    """What one pass over the decision times produced."""

    fills: list[Fill]
    reads: int  # how often the strategy read signals
    stale: int  # orders not filled because their latest quote was older than max_quote_age


def _decide(strategy: Strategy, data: Dataset, bettable: frozenset[str], costs: Costs,
            max_quote_age: timedelta) -> Pass:
    """Ask the strategy at every decision time and commit its orders. Outcomes aren't touched here."""
    strategy = copy.deepcopy(strategy)  # a stateful strategy starts fresh in every pass (real, placebo)
    times = sorted({m.decide_at for m in data.markets if m.market_id in bettable})
    fills, reads, stale = [], 0, 0
    for t in times:
        view = View(data, t, costs, bettable)
        orders = list(strategy(view) or ())
        open_ids = {m.market_id for m in view.open_markets()}
        for o in orders:
            f = _fill(o, view, open_ids, max_quote_age)
            if f is None:
                stale += 1
            else:
                fills.append(f)
        reads += view.signal_reads
    return Pass(fills, reads, stale)


def _settle(fills: list[Fill], data: Dataset, costs: Costs) -> list[dict]:
    """Bets with profit, from outcomes, after every fill is committed."""
    bets = []
    for f in fills:
        o = data.outcome_by_id.get(f.market_id)
        if o is None:
            continue  # never resolved: no profit to count
        won = o.won if f.side == "yes" else not o.won
        cost = cost_per_share(f.mid, costs.added, costs.fee_rate)
        bets.append({
            "market_id": f.market_id,
            "target": data.by_id[f.market_id].day,
            "t": f.t,
            "side": f.side,
            "size": f.size,
            "mid": f.mid,
            "cost": cost,
            "quote_age_min": f.quote_age_min,
            "won": won,
            "profit": settle(cost, won, f.size),
        })
    return bets


def _per_bet(bets: list[dict]) -> float | None:
    return sum(b["profit"] for b in bets) / len(bets) if bets else None


def cost_curve(fills: list[Fill], data: Dataset, fee_rate: float) -> list[dict]:
    """Profit per bet with the same committed orders re-priced at each added cost. Unlike the weather curve, picks
    aren't redone: a strategy's choices may depend on costs in ways the harness can't replay cheaply, so this
    answers "what if the real spread was wider than assumed for these picks"."""
    return [{"added": c, "profit_per_bet": _per_bet(_settle(fills, data, Costs(c, fee_rate)))} for c in CURVE_COSTS]


def one_sided_p(mean: float | None, lo: float, hi: float) -> float:
    """p-value for "profit per bet > 0" from a 95% bootstrap range, by a normal approximation:
    se = (hi - lo) / (2 · 1.96). Rough, but it lets the trial count set the bar."""
    if mean is None or not (hi > lo):
        return math.nan
    return float(norm.sf(mean / ((hi - lo) / (2 * 1.959964))))


@dataclass(frozen=True)
class Report:
    trial_id: str
    hypothesis: str
    strategy: str
    split: str
    n_bets: int
    staked: float
    profit: float
    profit_per_bet: float | None
    range_dates: tuple[float, float]
    range_weeks: tuple[float, float]
    p_value: float
    bar: Bar
    placebo_bets: int
    placebo_profit_per_bet: float | None
    placebo_informative: bool
    unsettled: int  # committed orders whose market never resolved; not in n_bets
    stale: int  # orders not filled: the latest quote was older than max_quote_age; not in n_bets
    max_quote_age: timedelta
    quote_age_min: tuple[float | None, float | None]  # median and max age of the quotes the fills used, minutes
    curve: list[dict]
    break_even: float | None
    n_trials: int
    headline: dict = field(repr=False)  # what the trial log holds for this run
    bets: list[dict] = field(repr=False)

    @property
    def passes_bar(self) -> bool:
        return not math.isnan(self.p_value) and self.p_value <= self.bar.p_max

    def lines(self) -> list[str]:
        def usd(x):
            if x is None or (isinstance(x, float) and math.isnan(x)):
                return "n/a"
            return f"-${-x:,.3f}" if x < 0 else f"${x:,.3f}"

        def age(x):
            return "n/a" if x is None else f"{x:,.0f} min"

        first, last = self.curve[0]["profit_per_bet"], self.curve[-1]["profit_per_bet"]
        if self.break_even is not None:
            be = f"{self.break_even * 100:.1f}c"
        elif first is not None and first <= 0:
            be = "none: zero or negative even with no added cost"
        else:
            be = f"none: still positive at {self.curve[-1]['added'] * 100:.0f}c" if last else "n/a (no bets)"
        placebo = (f"{self.placebo_bets} bets, {usd(self.placebo_profit_per_bet)} per bet" if self.placebo_informative
                   else "not informative: the strategy read no signals, so the placebo is the same run")
        return [
            f"# Trial {self.trial_id}: {self.strategy} on {self.split} ({self.hypothesis})",
            "",
            "| | |",
            "|---|---|",
            f"| bets | {self.n_bets} (${self.staked:,.0f} staked; {self.unsettled} orders never resolved, left out) |",
            f"| orders at stale quotes | {self.stale} not filled (latest quote older than "
            f"{self.max_quote_age.total_seconds() / 60:g} min) |",
            f"| quote age at fill | {age(self.quote_age_min[0])} median, {age(self.quote_age_min[1])} max |",
            f"| profit per bet | {usd(self.profit_per_bet)} |",
            f"| 95% range, whole dates resampled | {usd(self.range_dates[0])} to {usd(self.range_dates[1])} |",
            f"| 95% range, whole weeks resampled | {usd(self.range_weeks[0])} to {usd(self.range_weeks[1])} |",
            f"| one-sided p (week blocks, normal approx.) | {self.p_value:.4g} |",
            f"| bar after {self.n_trials} trials in this family | p <= {self.bar.p_max:.4g} "
            f"({'passes' if self.passes_bar else 'does not pass'}) |",
            f"| placebo (signals shuffled within date) | {placebo} |",
            f"| break-even added cost (same picks) | {be} |",
            "",
            "A placebo that makes money means the harness or the data is manufacturing profit. A result that "
            "doesn't pass the bar is what luck across this many trials would produce.",
        ]


def run(strategy: Strategy, data: Dataset, *, hypothesis: str, split: str, sealed: SealedSplit,
        registry: TrialRegistry, costs: Costs = Costs(), max_quote_age: timedelta = MAX_QUOTE_AGE,
        alpha: float = 0.05) -> Report:
    """Run one trial. `split` is "train" or "validation"; a validation run also sees the train dates as history
    but only bets on validation dates. An order whose latest quote is older than `max_quote_age` isn't filled; it's
    counted as stale."""
    if not isinstance(max_quote_age, timedelta) or max_quote_age < timedelta(0):
        raise ValueError(f"max_quote_age must be a timedelta of zero or more, got {max_quote_age!r}")
    if split == "train":
        visible_days = sealed.train_days(data.days)
        bet_days = set(visible_days)
    elif split == "validation":
        bet_days = set(sealed.validation_days(data.days))
        visible_days = sealed.train_days(data.days) + sorted(bet_days)
    else:
        raise ValueError(f"split must be 'train' or 'validation', got {split!r}; the holdout isn't searched on")
    visible = data.restrict(visible_days)
    bettable = frozenset(m.market_id for m in visible.markets if m.day in bet_days)
    name = getattr(strategy, "name", None) or getattr(strategy, "__name__", None) or type(strategy).__name__

    # The trial counts from here, before the strategy sees anything: a run that raises, is interrupted or is killed
    # still counts toward its family.
    trial = registry._start(
        hypothesis=hypothesis, strategy=name, params=dict(getattr(strategy, "params", {}) or {}), split=split,
        fingerprint=fingerprint(visible), costs={"added": costs.added, "fee_rate": costs.fee_rate},
        max_quote_age=max_quote_age.total_seconds(),
    )
    try:
        report = _evaluate(strategy, visible, bettable, costs, max_quote_age, trial, registry, name, alpha)
    except BaseException as e:
        registry._finish(trial["trial_id"], status=f"raised: {type(e).__name__}")
        raise
    registry._finish(trial["trial_id"], status=DONE, n_bets=report.n_bets, headline=report.headline)
    return report


def _evaluate(strategy: Strategy, visible: Dataset, bettable: frozenset[str], costs: Costs,
              max_quote_age: timedelta, trial: dict, registry: TrialRegistry, name: str, alpha: float) -> Report:
    real = _decide(strategy, visible, bettable, costs, max_quote_age)
    placebo = _decide(strategy, shuffle_signals(visible), bettable, costs, max_quote_age)
    fills, reads = real.fills, real.reads
    bets = _settle(fills, visible, costs)
    placebo_bets = _settle(placebo.fills, visible, costs)
    ages = [f.quote_age_min for f in fills]

    per_bet = _per_bet(bets)
    r_dates = bootstrap_range(bets)
    r_weeks = block_bootstrap_range(bets)
    p = one_sided_p(per_bet, *r_weeks)
    curve = cost_curve(fills, visible, costs.fee_rate)
    n_trials = registry.count(trial["hypothesis"])  # this trial included
    bar = significance_bar(n_trials, alpha)
    headline = {
        "profit": sum(b["profit"] for b in bets),
        "profit_per_bet": per_bet,
        "range_dates": list(r_dates),
        "range_weeks": list(r_weeks),
        "p_value": p,
        "bar_p_max": bar.p_max,
        "placebo_profit_per_bet": _per_bet(placebo_bets),
        "placebo_informative": reads > 0,
        "unsettled": len(fills) - len(bets),
        "stale": real.stale,
        "quote_age_median_min": statistics.median(ages) if ages else None,
        "quote_age_max_min": max(ages) if ages else None,
        "break_even": break_even(curve),
    }
    return Report(
        trial_id=trial["trial_id"], hypothesis=trial["hypothesis"], strategy=name, split=trial["split"],
        n_bets=len(bets), staked=sum(b["size"] for b in bets), profit=headline["profit"], profit_per_bet=per_bet,
        range_dates=r_dates, range_weeks=r_weeks, p_value=p, bar=bar, placebo_bets=len(placebo_bets),
        placebo_profit_per_bet=headline["placebo_profit_per_bet"], placebo_informative=reads > 0,
        unsettled=headline["unsettled"], stale=real.stale, max_quote_age=max_quote_age,
        quote_age_min=(headline["quote_age_median_min"], headline["quote_age_max_min"]), curve=curve, break_even=headline["break_even"], n_trials=n_trials,
        headline=headline, bets=bets,
    )

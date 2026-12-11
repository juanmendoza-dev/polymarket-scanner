"""Run a strategy through the harness: time-gated views, costs, settlement after commit, honest statistics, and a
trial logged every time.

What `run` does, in order:
1. Takes the run's dates from the sealed split (train, or validation with train as history). Holdout dates never
   enter the data the strategy sees.
2. At each decision time, builds a fresh View at t and asks the strategy for orders. Orders are filled at the latest
   quote at or before t, plus the added cost and taker fee. An order whose latest quote is older than
   `max_quote_age` isn't filled and is counted as stale.
3. Only after every decision is made, settles the fills against the outcomes.
4. Reports profit per bet, a date-clustered and a week-block bootstrap range (the weather package's), a one-sided
   p-value, the larger of a t on ISO-week totals and a simulation of no-edge bets whose weeks share a shock (none
   below MIN_WEEKS weeks), a placebo with the signals shuffled within each date, a break-even added cost curve, and the trial count.
5. Logs the trial: a start line before the strategy sees any data, and a finish line with the result, or with the
   exception that ended the run. There is no way to run without logging, and a run that fails still counts.
"""

import hashlib
import inspect
import json
import math
import random
import statistics
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
from scipy.stats import f as f_dist
from scipy.stats import norm
from scipy.stats import t as student_t

from pmscan.research.holdout import DEFAULT_SPLIT, SealedSplit
from pmscan.research.passes import HASH_SEED, Fill, Pass, check_holds_no_data, pickled, run_passes
from pmscan.research.strategy import Costs, Dataset, Strategy
from pmscan.research.trials import ALPHA, DEFAULT_PATH, DONE, Bar, TrialRegistry, family_of, significance_bar
from pmscan.weather.diagnostics import CURVE_COSTS, break_even
from pmscan.weather.rule import cost_per_share, settle
from pmscan.weather.summary import block_bootstrap_range, bootstrap_range, week_of

PLACEBO_SEED = 0
MAX_QUOTE_AGE = timedelta(minutes=90)  # an order whose latest quote is older than this isn't filled
MIN_WEEKS = 8  # with bets in fewer ISO weeks than this there is no p-value, and the run can't pass the bar
SIM_DRAWS = 20_000  # most no-edge samples per simulated p-value; it can't go below 1 / SIM_DRAWS (0.00005)
SIM_HITS = 50  # the simulation stops once this many samples reach the observed t
SIM_SEED = 0
WEEK_ICC_LEVEL = 0.90  # the week shock is sized at this upper confidence bound of the within-week correlation
MAX_RHO = 0.95  # the largest latent correlation the week shock can have
_COST_BUCKET = 0.005  # costs are grouped to this width when week_rho counts pairs of bets
_GL_NODES, _GL_WEIGHTS = np.polynomial.legendre.leggauss(24)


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


def source_sha(strategy: Strategy) -> str | None:
    """sha256 of the strategy's source (its function, or its class), so two trials with the same name and params
    but different code can be told apart. None when Python can't find the source."""
    target = strategy if inspect.isfunction(strategy) or inspect.ismethod(strategy) else type(strategy)
    try:
        return hashlib.sha256(inspect.getsource(target).encode("utf-8")).hexdigest()
    except (OSError, TypeError):
        return None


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


def _placebo_problem(real: Pass, placebo: Pass) -> str | None:
    """Why the placebo can't be trusted, or None. Both mean state carried from one pass to the other (or the
    strategy isn't deterministic)."""
    if real.fills and not placebo.fills:
        return "broken: the placebo made no bets while the real pass did"
    if real.reads == 0 and placebo.fills != real.fills:
        return "broken: the strategy read no signals, yet the placebo's bets differ from the real ones"
    return None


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


def _never_open(data: Dataset, bettable: frozenset[str]) -> int:
    """Bettable markets that resolved at or before their decision time. They're never offered to the strategy, so
    if early resolution goes with one side (a "by date" market resolves early when Yes happens), the sample leans to
    the other side. The count makes that visible."""
    return sum(1 for m in data.markets if m.market_id in bettable and (o := data.outcome_by_id.get(m.market_id))
               and o.resolved_at <= m.decide_at)


def _per_bet(bets: list[dict]) -> float | None:
    return sum(b["profit"] for b in bets) / len(bets) if bets else None


def cost_curve(fills: list[Fill], data: Dataset, fee_rate: float) -> list[dict]:
    """Profit per bet with the same committed orders re-priced at each added cost. Unlike the weather curve, picks
    aren't redone: a strategy's choices may depend on costs in ways the harness can't replay cheaply, so this
    answers "what if the real spread was wider than assumed for these picks"."""
    return [{"added": c, "profit_per_bet": _per_bet(_settle(fills, data, Costs(c, fee_rate)))} for c in CURVE_COSTS]


def weeks(bets: list[dict]) -> int:
    """How many ISO weeks the bets' target dates fall in."""
    return len({week_of(b["target"]) for b in bets})


def one_sided_p(bets: list[dict]) -> float:
    """p-value for "profit per bet > 0" from a cluster-robust t on ISO-week totals, with G − 1 degrees of freedom.
    `run` uses `p_value`, the larger of this and a simulated p; this alone is too optimistic for favourite bets.

    With T_g the profit and n_g the bets in week g, N the bets and G the weeks: mean = ΣT_g / N, and
    se = sqrt(G / (G − 1) · Σ(T_g − mean · n_g)²) / N. Bets in one week share weather and news, so the week is the
    unit of evidence, not the bet. NaN with fewer than two weeks or no spread between weeks. `run` gives no
    p-value at all below MIN_WEEKS weeks; this function doesn't check that."""
    by_week: dict = defaultdict(lambda: [0.0, 0])
    for b in bets:
        cell = by_week[week_of(b["target"])]
        cell[0] += b["profit"]
        cell[1] += 1
    g = len(by_week)
    if g < 2:
        return math.nan
    n = sum(c for _, c in by_week.values())
    mean = sum(t for t, _ in by_week.values()) / n
    se = math.sqrt(g / (g - 1) * sum((t - mean * c) ** 2 for t, c in by_week.values())) / n
    if not se > 0:
        return math.nan
    return float(student_t.sf(mean / se, g - 1))


def _week_t(profits: np.ndarray, onehot: np.ndarray, n_g: np.ndarray) -> np.ndarray:
    """The week-total t of one_sided_p, for each row of `profits` (one row per sample, one column per bet)."""
    totals = profits @ onehot
    n, g = n_g.sum(), len(n_g)
    mean = totals.sum(axis=-1) / n
    se = np.sqrt(g / (g - 1) * ((totals - mean[..., None] * n_g) ** 2).sum(axis=-1)) / n
    with np.errstate(divide="ignore", invalid="ignore"):
        return mean / se


def _week_columns(bets: list[dict]) -> tuple[np.ndarray, int]:
    """Each bet's ISO week as a column number, and how many weeks there are."""
    index: dict = {}
    by_target: dict = {}  # many bets share a date; work out each date's week once
    cols = np.array([by_target[b["target"]] if b["target"] in by_target else
                     by_target.setdefault(b["target"], index.setdefault(week_of(b["target"]), len(index)))
                     for b in bets], dtype=int)
    return cols, len(index)


def week_icc(bets: list[dict], level: float = WEEK_ICC_LEVEL) -> tuple[float, float]:
    """How much the bets of one ISO week win or lose together: the intraclass correlation of `won - cost` within
    weeks (the one-way ANOVA estimator), and its one-sided upper confidence bound at `level` (from the F
    distribution of the between- and within-week mean squares). Both are 0 or more; (0, 0) when no week has two bets.

    The estimate is centred on the sample's own win rate, so an edge doesn't hide or fake a correlation. It is low in
    exactly the samples that pass by luck when weeks do move together: weeks that all look alike are what makes the t
    large. So the simulation uses the bound, which is widest when there are few weeks, not the estimate."""
    cols, g = _week_columns(bets)
    n = len(bets)
    if g < 2 or n <= g:
        return 0.0, 0.0
    resid = np.array([float(bool(b["won"])) - float(b["cost"]) for b in bets])
    n_g = np.bincount(cols, minlength=g).astype(float)
    means = np.bincount(cols, weights=resid, minlength=g) / n_g
    msb = float((n_g * (means - resid.mean()) ** 2).sum()) / (g - 1)
    msw = float(((resid - means[cols]) ** 2).sum()) / (n - g)
    if not msw > 0:  # every week all alike inside: as correlated as it gets, or nothing varies at all
        return (1.0, 1.0) if msb > 0 else (0.0, 0.0)
    n0 = (n - float((n_g ** 2).sum()) / n) / (g - 1)  # the average week size, for unequal weeks
    f_obs = msb / msw
    f_high = f_obs / float(f_dist.ppf(1 - level, g - 1, n - g))
    return max(0.0, (f_obs - 1) / (f_obs + n0 - 1)), max(0.0, (f_high - 1) / (f_high + n0 - 1))


def week_rho(bets: list[dict], icc: float) -> float:
    """The latent correlation of the simulation's week shock that gives these bets a within-week correlation of
    `icc`, at most MAX_RHO.

    In the shock model, bet i wins when sqrt(rho)·Z_week + sqrt(1 − rho)·e_i < Φ⁻¹(cost_i), with Z and e standard
    normal: it still wins with probability exactly its cost, and bets in a week share Z. Two bets i and j in a week
    then have covariance Φ₂(a_i, a_j; rho) − cost_i·cost_j, which is the integral of the bivariate normal density
    from 0 to rho. The rho returned makes the average covariance over every pair of bets in the same week, divided by
    the average variance cost·(1 − cost), equal `icc`. Pairs are counted with costs grouped to _COST_BUCKET."""
    if not icc > 0:
        return 0.0
    cols, g = _week_columns(bets)
    cost = np.array([float(b["cost"]) for b in bets])
    steps = round(1 / _COST_BUCKET)
    key = np.clip(np.round(cost / _COST_BUCKET).astype(int), 1, steps - 1)
    levels, which = np.unique(key, return_inverse=True)
    counts = np.zeros((g, len(levels)))
    np.add.at(counts, (cols, which), 1.0)
    pairs = counts.T @ counts - np.diag(counts.sum(axis=0))  # pairs of different bets in the same week
    if not pairs.sum() > 0:
        return 0.0
    i, j = np.nonzero(pairs)
    weight = pairs[i, j] / pairs.sum()
    h, k = norm.ppf(levels[i] * _COST_BUCKET), norm.ppf(levels[j] * _COST_BUCKET)
    variance = float((cost * (1 - cost)).mean())

    def icc_at(rho: float) -> float:
        r = (rho / 2 * (_GL_NODES + 1))[:, None]  # Gauss-Legendre nodes on [0, rho]
        density = np.exp(-(h * h - 2 * r * h * k + k * k) / (2 * (1 - r * r))) / (2 * np.pi * np.sqrt(1 - r * r))
        covariance = rho / 2 * (_GL_WEIGHTS[:, None] * density).sum(axis=0)
        return float((weight * covariance).sum()) / variance

    if icc_at(MAX_RHO) <= icc:
        return MAX_RHO
    low, high = 0.0, MAX_RHO
    for _ in range(30):
        mid = (low + high) / 2
        low, high = (mid, high) if icc_at(mid) < icc else (low, mid)
    return high


def week_shock(bets: list[dict]) -> dict:
    """The within-week correlation of the bets (estimate and upper bound) and the latent rho the simulation uses."""
    icc, bound = week_icc(bets)
    return {"icc": icc, "icc_bound": bound, "rho": week_rho(bets, bound)}


def simulated_p(bets: list[dict], seed: int = SIM_SEED, rho: float = 0.0) -> float:
    """p-value for "profit per bet > 0" from simulated no-edge samples: the share of samples whose week-total t
    (the statistic of one_sided_p) is at least the observed one.

    In a sample each bet wins with probability equal to its cost per share, so with no edge its expected profit is
    exactly 0: the boundary of "profit per bet <= 0". The payoffs keep their real shape, so a favourite (+5c most of
    the time, -$1 now and then) is judged against its own lopsided tail, which the t's textbook tail misses. With
    rho = 0 bets win independently; with rho > 0 the bets of a week share a shock of that latent correlation (see
    week_rho), and still win with probability equal to their cost. Samples are drawn until SIM_HITS of them reach
    the observed t, then p = SIM_HITS / drawn; if fewer do within SIM_DRAWS - 1 samples, p = (hits + 1) / SIM_DRAWS
    (Besag and Clifford's sequential Monte Carlo p-value: valid, and quick when p is large). So p is never below
    1 / SIM_DRAWS. Ties count against the strategy. Seeded, so a run gives the same p every time. Bets need target,
    won, cost and size."""
    if not 0 <= rho < 1:
        raise ValueError(f"rho must be from 0 up to 1, got {rho!r}")
    cols, g = _week_columns(bets)
    if g < 2:
        return math.nan
    cost = np.array([b["cost"] for b in bets], dtype=float)
    size = np.array([b["size"] for b in bets], dtype=float)
    won = np.array([bool(b["won"]) for b in bets])
    payout = size / cost  # what a winning bet pays back, as settle() has it
    onehot = np.zeros((len(bets), g))
    onehot[np.arange(len(bets)), cols] = 1.0
    n_g = onehot.sum(axis=0)
    observed = float(_week_t(payout * won - size, onehot, n_g))
    if not math.isfinite(observed):
        return math.nan
    floor = observed - 1e-9 * max(1.0, abs(observed))  # within rounding of the observed t counts as reaching it
    threshold = norm.ppf(cost)
    rng = np.random.default_rng(seed)
    drawn = hits = 0
    batch = 64
    while drawn < SIM_DRAWS - 1:
        k = min(batch, SIM_DRAWS - 1 - drawn, max(1, 2_000_000 // len(bets)))  # at most ~16MB of draws at once
        if rho > 0:
            shared = rng.standard_normal((k, g))[:, cols]
            wins = math.sqrt(rho) * shared + math.sqrt(1 - rho) * rng.standard_normal((k, len(bets))) < threshold
        else:
            wins = rng.random((k, len(bets))) < cost
        t = _week_t(wins * payout - size, onehot, n_g)
        reached = np.cumsum(~(t < floor))  # NaN (no spread in a sample) counts against the strategy too
        if hits + reached[-1] >= SIM_HITS:
            return SIM_HITS / (drawn + int(np.argmax(hits + reached >= SIM_HITS)) + 1)
        hits += int(reached[-1])
        drawn += k
        batch *= 2
    return (hits + 1) / SIM_DRAWS


def _larger(p_t: float, p_sim: float) -> float:
    """The p `run` judges by: the larger of the two, or NaN when the t has none. The t allows for bets in one week
    moving together but misses skew when weeks are few; the simulation keeps the payoffs' skew and gives the weeks a
    shared shock sized from the upper bound of their correlation."""
    return math.nan if math.isnan(p_t) else max(p_t, p_sim)


def p_value(bets: list[dict]) -> float:
    """The larger of one_sided_p (t on week totals) and simulated_p (no-edge samples, with the week shock of
    week_shock). This is what `run` reports and judges, above MIN_WEEKS weeks."""
    p_t = one_sided_p(bets)
    return _larger(p_t, simulated_p(bets, rho=week_shock(bets)["rho"]) if not math.isnan(p_t) else math.nan)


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
    n_weeks: int  # ISO weeks with bets; below MIN_WEEKS there's no p-value
    p_value: float  # the larger of the two below; what the bar is checked against
    p_week_t: float  # t on ISO-week totals
    p_simulated: float  # share of simulated no-edge samples with a t at least as large
    week_icc: tuple[float, float]  # within-week correlation of the bets: estimate, and the upper bound the shock uses
    sim_rho: float  # latent correlation of the simulation's week shock
    bar: Bar
    placebo_bets: int
    placebo_profit_per_bet: float | None
    placebo_informative: bool
    placebo_problem: str | None  # set when the placebo can't be trusted; the run then doesn't pass the bar
    unsettled: int  # committed orders whose market never resolved; not in n_bets
    stale: int  # orders not filled: the latest quote was older than max_quote_age; not in n_bets
    never_open: int  # bettable markets that resolved at or before their own decision time, so were never offered
    max_quote_age: timedelta
    costs: Costs
    quote_age_min: tuple[float | None, float | None]  # median and max age of the quotes the fills used, minutes
    curve: list[dict]
    break_even: float | None
    n_trials: int
    isolated: bool  # each pass ran in a fresh interpreter
    log_path: str
    split_path: str
    headline: dict = field(repr=False)  # what the trial log holds for this run
    bets: list[dict] = field(repr=False)

    @property
    def default_paths(self) -> bool:
        return (Path(self.log_path) == DEFAULT_PATH.resolve()
                and Path(self.split_path).resolve() == DEFAULT_SPLIT.resolve())

    @property
    def non_default(self) -> list[str]:
        """The run's settings that differ from the module defaults. A family keeps the values of its first trial."""
        out = []
        if self.max_quote_age != MAX_QUOTE_AGE:
            out.append(f"max_quote_age {self.max_quote_age.total_seconds() / 60:,g} min (default "
                       f"{MAX_QUOTE_AGE.total_seconds() / 60:,g})")
        if self.costs != Costs():
            out.append(f"costs {self.costs.added * 100:g}c added, fee rate {self.costs.fee_rate:g} (default "
                       f"{Costs().added * 100:g}c, {Costs().fee_rate:g})")
        return out

    @property
    def passes_bar(self) -> bool:
        return not math.isnan(self.p_value) and self.p_value <= self.bar.p_max and self.placebo_problem is None

    def lines(self) -> list[str]:
        def usd(x):
            if x is None or (isinstance(x, float) and math.isnan(x)):
                return "n/a"
            return f"-${-x:,.3f}" if x < 0 else f"${x:,.3f}"

        if self.n_weeks < MIN_WEEKS:
            p_text = f"n/a: too few weeks to judge ({self.n_weeks} of the {MIN_WEEKS} needed)"
        else:
            p_text = (f"{self.p_value:.4g} (t {self.p_week_t:.4g}, simulated {self.p_simulated:.4g} with a week shock "
                      f"of latent correlation {self.sim_rho:.3g}, from the {WEEK_ICC_LEVEL:.0%} upper bound "
                      f"{self.week_icc[1]:.3g} of the within-week correlation; estimate {self.week_icc[0]:.3g})")

        def pct(x):
            return "n/a" if x is None else f"{x * 100:+.2f}%"

        def age(x):
            return "n/a" if x is None else f"{x:,.0f} min"

        first, last = self.curve[0]["profit_per_bet"], self.curve[-1]["profit_per_bet"]
        if self.break_even is not None:
            be = f"{self.break_even * 100:.1f}c"
        elif first is not None and first <= 0:
            be = "none: zero or negative even with no added cost"
        else:
            be = (f"none: still positive at {self.curve[-1]['added'] * 100:.0f}c" if last is not None
                  else "n/a (no bets)")
        placebo = (f"{self.placebo_bets} bets, {usd(self.placebo_profit_per_bet)} per bet" if self.placebo_informative
                   else "not informative: the placebo made exactly the same bets (the strategy reads no signals, or "
                        "shuffling them changed nothing)")
        if self.placebo_problem:
            placebo = f"**{self.placebo_problem}** ({self.placebo_bets} bets)"
        isolation = ("isolated: true (each pass ran in a fresh interpreter)" if self.isolated else
                     "isolated: false (both passes ran in this process; module or class state can carry over, and the "
                     "strategy can alter fills)")
        return [
            f"# Trial {self.trial_id}: {self.strategy} on {self.split} ({self.hypothesis})",
            "",
            "| | |",
            "|---|---|",
            f"| bets | {self.n_bets} (${self.staked:,.0f} staked; {self.unsettled} orders never resolved, left out) |",
            f"| markets never offered | {self.never_open} resolved at or before their own decision time |",
            f"| orders at stale quotes | {self.stale} not filled (latest quote older than "
            f"{self.max_quote_age.total_seconds() / 60:g} min) |",
            f"| quote age at fill | {age(self.quote_age_min[0])} median, {age(self.quote_age_min[1])} max |",
            f"| profit per bet | {usd(self.profit_per_bet)} |",
            f"| profit per dollar staked | {pct(self.profit / self.staked if self.staked else None)} |",
            f"| 95% range, whole dates resampled | {usd(self.range_dates[0])} to {usd(self.range_dates[1])} |",
            f"| 95% range, whole weeks resampled | {usd(self.range_weeks[0])} to {usd(self.range_weeks[1])} |",
            f"| one-sided p (larger of a t on {self.n_weeks} ISO-week totals and simulated no-edge bets) | {p_text} |",
            f"| bar after {self.n_trials} trials in this family | p <= {self.bar.p_max:.4g} "
            f"({'passes' if self.passes_bar else 'does not pass'}) |",
            f"| placebo (signals shuffled within date) | {placebo} |",
            f"| break-even added cost (same picks) | {be} |",
            f"| isolation | {isolation} |",
            *([f"| settings fixed for this family | {'; '.join(self.non_default)} |"] if self.non_default else []),
            *([] if self.default_paths else
              [f"| paths | trial log {self.log_path}, split {self.split_path}: not the repo's data/research, so "
               "this trial isn't in its count |"]),
            "",
            "A placebo that makes money means the harness or the data is manufacturing profit. A result that "
            "doesn't pass the bar is what luck across this many trials would produce.",
        ]


def run(strategy: Strategy, data: Dataset, *, hypothesis: str, split: str, sealed: SealedSplit | None = None,
        registry: TrialRegistry | None = None, costs: Costs = Costs(), max_quote_age: timedelta = MAX_QUOTE_AGE,
        isolate: bool = True) -> Report:
    """Run one trial. `split` is "train" or "validation"; a validation run also sees the train dates as history
    but only bets on validation dates. An order whose latest quote is older than `max_quote_age` isn't filled; it's
    counted as stale.

    Each pass runs in a fresh interpreter by default, so the strategy must be picklable (defined at module level).
    `isolate=False` runs both passes in this process instead, for code that has to be watched through a closure;
    the report and the trial log then say isolated: false.

    `sealed` and `registry` default to the repo's data/research files, wherever Python was started. Passing others
    is for tests; the report and the trial line then show the paths. The bar is always set at ALPHA."""
    family_of(hypothesis)  # a misspelt id would start a family of its own
    # Plain values only, rebuilt here and used from here on: a subclass could show the log one value and act on
    # another (review 11, N).
    if type(max_quote_age) is not timedelta or type(costs) is not Costs:
        raise TypeError(f"max_quote_age must be a plain timedelta and costs a plain Costs, got "
                        f"{type(max_quote_age).__name__} and {type(costs).__name__}")
    max_quote_age = timedelta(seconds=float(max_quote_age.total_seconds()))
    costs = Costs(float(costs.added), float(costs.fee_rate))
    if max_quote_age < timedelta(0):
        raise ValueError(f"max_quote_age must be zero or more, got {max_quote_age!r}")
    if not all(math.isfinite(x) and x >= 0 for x in (costs.added, costs.fee_rate)):
        # every fill is a taker fill: a negative cost is a rebate it never gets, and makes a no-edge strategy pass
        raise ValueError(f"costs must be finite and zero or more, got added {costs.added!r}, fee_rate "
                         f"{costs.fee_rate!r}")
    if split not in ("train", "validation"):
        raise ValueError(f"split must be 'train' or 'validation', got {split!r}; the holdout isn't searched on")
    sealed = sealed if sealed is not None else SealedSplit()
    registry = registry if registry is not None else TrialRegistry()
    if split == "train":
        visible_days = sealed.train_days(data.days)
        bet_days = set(visible_days)
    else:
        bet_days = set(sealed.validation_days(data.days))
        visible_days = sealed.train_days(data.days) + sorted(bet_days)
    visible = data.restrict(visible_days)
    bettable = frozenset(m.market_id for m in visible.markets if m.day in bet_days)
    # From here on strategy code can run (a `name` property, `__getstate__` while pickling, the passes themselves),
    # and it could look up the stack. This frame holds only what the run may see. The caller's frame still holds
    # whatever it loaded: loading through SealedSplit.visible() is what keeps holdout rows out of the process.
    del data
    name = getattr(strategy, "name", None) or getattr(strategy, "__name__", None) or type(strategy).__name__
    # Refused before the trial starts (it never ran): a strategy that can't be sent to a fresh process, or that holds
    # a Dataset or Outcome of its own. In-process, a dry run checks the second.
    if isolate:
        blob = pickled(strategy)
    else:
        check_holds_no_data(strategy)
        blob = None

    # The trial counts from here, before the strategy sees anything (the registry refuses it first if the family ran
    # on another split): a run that raises, is interrupted or is killed still counts toward its family.
    trial = registry._start(
        hypothesis=hypothesis, strategy=name, params=dict(getattr(strategy, "params", {}) or {}), split=split,
        fingerprint=fingerprint(visible), costs={"added": costs.added, "fee_rate": costs.fee_rate},
        max_quote_age=max_quote_age.total_seconds(), isolated=isolate, alpha=ALPHA, placebo_seed=PLACEBO_SEED,
        split_path=str(sealed.split_path.resolve()), split_sha=sealed.split_sha, source_sha=source_sha(strategy),
        p_simulation={"draws": SIM_DRAWS, "hits": SIM_HITS, "seed": SIM_SEED, "method": "week shock",
                      "icc_level": WEEK_ICC_LEVEL, "max_rho": MAX_RHO},
        hash_seed=HASH_SEED if isolate else None,  # in process, whatever this interpreter started with
    )
    try:
        report = _evaluate(strategy, blob, visible, bettable, costs, max_quote_age, trial, registry, name)
    except BaseException as e:
        registry._finish(trial["trial_id"], status=f"raised: {type(e).__name__}")
        raise
    registry._finish(trial["trial_id"], status=DONE, n_bets=report.n_bets, headline=report.headline)
    return report


def _evaluate(strategy: Strategy, blob: bytes | None, visible: Dataset, bettable: frozenset[str], costs: Costs,
              max_quote_age: timedelta, trial: dict, registry: TrialRegistry, name: str) -> Report:
    worlds = [visible, shuffle_signals(visible, PLACEBO_SEED)]
    real, placebo = run_passes(strategy, blob, worlds, bettable, costs, max_quote_age)
    fills = real.fills
    informative = placebo.fills != real.fills  # identical bets tell nothing, whatever the strategy read
    bets = _settle(fills, visible, costs)
    placebo_bets = _settle(placebo.fills, visible, costs)
    ages = [f.quote_age_min for f in fills]

    per_bet = _per_bet(bets)
    r_dates = bootstrap_range(bets)
    r_weeks = block_bootstrap_range(bets)
    n_weeks = weeks(bets)
    p_t = one_sided_p(bets) if n_weeks >= MIN_WEEKS else math.nan
    shock = week_shock(bets)
    p_sim = simulated_p(bets, rho=shock["rho"]) if not math.isnan(p_t) else math.nan
    p = _larger(p_t, p_sim)
    curve = cost_curve(fills, visible, costs.fee_rate)
    n_trials = registry.count(trial["hypothesis"])  # this trial included
    bar = significance_bar(n_trials, ALPHA)
    headline = {
        "profit": sum(b["profit"] for b in bets),
        "staked": sum(b["size"] for b in bets),
        "profit_per_bet": per_bet,
        "range_dates": list(r_dates),
        "range_weeks": list(r_weeks),
        "n_weeks": n_weeks,
        "p_value": p,
        "p_week_t": p_t,
        "p_simulated": p_sim,
        "week_icc": shock["icc"],
        "week_icc_bound": shock["icc_bound"],
        "sim_rho": shock["rho"],
        "bar_p_max": bar.p_max,
        "placebo_profit_per_bet": _per_bet(placebo_bets),
        "placebo_informative": informative,
        "placebo_problem": _placebo_problem(real, placebo),
        "unsettled": len(fills) - len(bets),
        "stale": real.stale,
        "never_open": _never_open(visible, bettable),
        "quote_age_median_min": statistics.median(ages) if ages else None,
        "quote_age_max_min": max(ages) if ages else None,
        "break_even": break_even(curve),
    }
    return Report(
        trial_id=trial["trial_id"], hypothesis=trial["hypothesis"], strategy=name, split=trial["split"],
        n_bets=len(bets), staked=headline["staked"], profit=headline["profit"], profit_per_bet=per_bet,
        range_dates=r_dates, range_weeks=r_weeks, n_weeks=n_weeks, p_value=p, p_week_t=p_t, p_simulated=p_sim,
        week_icc=(shock["icc"], shock["icc_bound"]), sim_rho=shock["rho"],
        bar=bar, placebo_bets=len(placebo_bets),
        placebo_profit_per_bet=headline["placebo_profit_per_bet"], placebo_informative=headline["placebo_informative"],
        placebo_problem=headline["placebo_problem"], unsettled=headline["unsettled"], stale=real.stale,
        never_open=headline["never_open"], max_quote_age=max_quote_age, costs=costs,
        quote_age_min=(headline["quote_age_median_min"], headline["quote_age_max_min"]), curve=curve,
        break_even=headline["break_even"], n_trials=n_trials, isolated=blob is not None, log_path=trial["log_path"],
        split_path=trial["split_path"], headline=headline, bets=bets,
    )

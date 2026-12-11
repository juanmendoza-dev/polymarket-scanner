import functools
import hashlib
import inspect
import itertools
import math
import random
import statistics
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest
from scipy.stats import f as f_dist
from scipy.stats import multivariate_normal, norm

from pmscan.research.harness import (
    DEFAULT_PATH,
    fingerprint,
    one_sided_p,
    p_value,
    run,
    shuffle_signals,
    simulated_p,
    week_icc,
    week_rho,
)
from pmscan.research.holdout import DEFAULT_SPLIT, EmbargoWarning, SealedSplit, SplitSpec, fix_split
from pmscan.research.strategy import Costs, Dataset, LookaheadError, Market, Order, OrderError, Outcome, Quote
from pmscan.research.synthetic import SignalEdge, buy_every_yes, make_world
from pmscan.research.trials import RegistryError, TrialRegistry
from research_strategies import (
    GivesUpWhenLosing,
    OnSide,
    ReturnsLookalikes,
    RewritesItsOrders,
    SizedOrders,
    SubclassedStrings,
    buy_every_no,
    follow_the_late_signal,
    follow_the_price_move,
)

# World: 2026-04-01 for 120 days. Train to 06-19, validation 06-20 to 07-19, holdout from 07-20.
SPEC = SplitSpec(holdout_from=date(2026, 7, 20), validation_from=date(2026, 6, 20))
HOLDOUT_FROM = date(2026, 7, 20)


@pytest.fixture
def lab(tmp_path):
    fix_split(SPEC, tmp_path / "split.json")
    sealed = SealedSplit(tmp_path / "split.json", tmp_path / "UNLOCK_HOLDOUT", tmp_path / "access.jsonl")
    return {"sealed": sealed, "registry": TrialRegistry(tmp_path / "trials.jsonl")}


@pytest.fixture(scope="module")
def edge_world() -> Dataset:
    return make_world(days=120, markets_per_day=30, edge_sd=0.10, seed=1)


def cost_literal(mid: float, added: float) -> float:
    """The weather cost formula written out: (mid + added) plus fee 0.01 × p × (1 − p) at that price."""
    p = mid + added
    return p + 0.01 * p * (1 - p)


def test_planted_edge_is_found(lab, edge_world):
    r = run(SignalEdge(), edge_world, hypothesis="H0.synthetic", split="train", **lab)
    assert r.n_bets > 500
    assert r.profit_per_bet > 0
    assert r.range_dates[0] > 0 and r.range_weeks[0] > 0
    assert r.passes_bar
    assert all(b["target"] < date(2026, 6, 20) for b in r.bets)


def test_placebo_of_planted_edge_loses(lab, edge_world):
    r = run(SignalEdge(), edge_world, hypothesis="H0.synthetic", split="train", **lab)
    assert r.placebo_informative
    assert r.placebo_bets > 200
    assert r.placebo_profit_per_bet < 0
    assert r.placebo_profit_per_bet < r.profit_per_bet - 0.2


def test_no_edge_loses_about_its_costs(lab):
    world = make_world(days=120, markets_per_day=100, edge_sd=0.0, seed=2)
    added = 0.05
    r = run(buy_every_yes, world, hypothesis="H0.synthetic", split="train", costs=Costs(added=added), **lab)
    # In this world Yes wins with probability equal to the mid, so the expected profit of each bet is
    # size × (mid / cost − 1), with the cost written out independently of the code.
    exp = [b["size"] * (b["mid"] / cost_literal(b["mid"], added) - 1) for b in r.bets]
    var = [(b["size"] / cost_literal(b["mid"], added)) ** 2 * b["mid"] * (1 - b["mid"]) for b in r.bets]
    expected = sum(exp) / len(exp)
    se = math.sqrt(sum(var)) / len(var)
    assert r.n_bets == 80 * 100
    assert expected < -0.2
    assert abs(r.profit_per_bet - expected) < 4 * se
    assert not r.passes_bar


def test_every_bet_pays_the_cost(lab, edge_world):
    added = 0.03
    r = run(SignalEdge(), edge_world, hypothesis="H0.synthetic", split="train", costs=Costs(added, 0.01), **lab)
    for b in r.bets:
        assert b["cost"] == pytest.approx(cost_literal(b["mid"], added), abs=1e-12)
        assert b["profit"] == pytest.approx(b["size"] / b["cost"] * b["won"] - b["size"], abs=1e-9)


def test_reading_the_future_raises(lab, edge_world):
    def peeker(view):
        for m in view.open_markets():
            view.signals(m.market_id, "late", until=view.t + timedelta(hours=6))
        return []

    with pytest.raises(LookaheadError):
        run(peeker, edge_world, hypothesis="H0.synthetic", split="train", isolate=False, **lab)
    assert [t["status"] for t in lab["registry"].trials()] == ["raised: LookaheadError"]


def test_reading_an_outcome_before_commit_raises(lab, edge_world):
    def cheat(view):
        return [Order(m.market_id, "yes" if view.outcome(m.market_id) else "no", 2.0) for m in view.open_markets()]

    with pytest.raises(LookaheadError, match="hasn't resolved"):
        run(cheat, edge_world, hypothesis="H0.synthetic", split="train", isolate=False, **lab)


def test_future_data_is_not_visible_by_default(lab, edge_world):
    seen = Counter()

    def looker(view):
        for m in view.open_markets():
            if m.decide_at != view.t:
                continue  # an older market's late signal can already be in the past
            seen["late"] += len(view.signals(m.market_id, "late"))
            q = view.quote(m.market_id)
            seen["future quotes"] += q is not None and q.ts > view.t
        return []

    run(looker, edge_world, hypothesis="H0.synthetic", split="train", isolate=False, **lab)
    assert seen == Counter({"late": 0, "future quotes": 0})


def test_past_outcomes_are_readable(lab, edge_world):
    counts = []

    def historian(view):
        counts.append(len(view.resolved()))
        return []

    run(historian, edge_world, hypothesis="H0.synthetic", split="train", isolate=False, **lab)
    counts = counts[: len(counts) // 2]  # the closure's list is shared by the real pass and the placebo pass
    assert counts[0] == 0
    assert counts[-1] == 78 * 30  # all but the last two train dates resolved by the last decision
    assert counts == sorted(counts)


def test_same_strategy_twice_logs_two_trials(lab, edge_world):
    r1 = run(SignalEdge(), edge_world, hypothesis="H0.synthetic", split="train", **lab)
    r2 = run(SignalEdge(), edge_world, hypothesis="H0.synthetic", split="train", **lab)
    trials = lab["registry"].trials()
    assert [t["trial_id"] for t in trials] == ["T00001", "T00002"]
    assert (r1.n_trials, r2.n_trials) == (1, 2)
    assert r2.bar.p_max == pytest.approx(r1.bar.p_max / 2)
    assert trials[0]["fingerprint"] == trials[1]["fingerprint"]
    assert trials[0]["strategy"] == "signal_edge" and trials[0]["params"] == {"min_edge": 0.03, "size": 2.0}
    assert trials[0]["n_bets"] == r1.n_bets
    assert trials[0]["headline"]["profit_per_bet"] == pytest.approx(r1.profit_per_bet)


def test_trial_records_split_and_costs(lab, edge_world):
    run(buy_every_yes, edge_world, hypothesis="H0.synthetic", split="validation", costs=Costs(0.04, 0.02), **lab)
    t = lab["registry"].trials()[0]
    assert t["split"] == "validation" and t["strategy"] == "buy_every_yes"
    assert t["costs"] == {"added": 0.04, "fee_rate": 0.02}


def test_holdout_split_is_refused(lab, edge_world):
    with pytest.raises(ValueError, match="holdout"):
        run(SignalEdge(), edge_world, hypothesis="H0.synthetic", split="holdout", **lab)
    assert lab["registry"].trials() == []


def test_validation_bets_only_on_validation_days_with_train_as_history(lab, edge_world):
    history = []

    def strat(view):
        history.append(len(view.resolved()))
        return SignalEdge()(view)

    r = run(strat, edge_world, hypothesis="H0.synthetic", split="validation", isolate=False, **lab)
    assert r.n_bets > 0
    assert all(date(2026, 6, 20) <= b["target"] < HOLDOUT_FROM for b in r.bets)
    assert history[0] >= 79 * 30  # every train date resolved before the first validation decision


def test_order_on_a_market_that_isnt_open_raises(lab, edge_world):
    def stale(view):
        done = view.resolved()
        return [Order(done[0].market_id, "yes", 2.0)] if done else []

    with pytest.raises(OrderError, match="isn't open"):
        run(stale, edge_world, hypothesis="H0.synthetic", split="train", isolate=False, **lab)


def test_price_only_strategy_gets_an_identical_placebo(lab, edge_world):
    def cheap_yes(view):
        return [Order(m.market_id, "yes", 2.0) for m in view.open_markets()
                if m.decide_at == view.t and view.quote(m.market_id).mid < 0.3]

    r = run(cheap_yes, edge_world, hypothesis="H0.synthetic", split="train", isolate=False, **lab)
    assert not r.placebo_informative
    assert r.placebo_bets == r.n_bets
    assert r.placebo_profit_per_bet == pytest.approx(r.profit_per_bet)


def test_shuffle_moves_signal_values_within_date_only(edge_world):
    small = edge_world.restrict(edge_world.days[:10])
    shuffled = shuffle_signals(small, seed=0)
    assert shuffled.quotes == small.quotes and shuffled.outcomes == small.outcomes
    before = {(s.market_id, s.name, s.ts): s.value for s in small.signals}
    after = {(s.market_id, s.name, s.ts): s.value for s in shuffled.signals}
    assert before.keys() == after.keys()
    for day in small.days:
        ids = {m.market_id for m in small.markets if m.day == day}
        for name in ("forecast", "late"):
            vals = lambda d: sorted(v for (mid, n, _), v in d.items() if mid in ids and n == name)  # noqa: E731
            assert vals(before) == vals(after)
    moved = sum(before[k] != after[k] for k in before if k[1] == "forecast")
    assert moved > 0.8 * len([k for k in before if k[1] == "forecast"])
    assert shuffle_signals(small, seed=0).signals == shuffled.signals


def test_cost_curve_reprices_the_same_picks(lab, edge_world):
    r = run(SignalEdge(), edge_world, hypothesis="H0.synthetic", split="train", **lab)
    per_bet = [row["profit_per_bet"] for row in r.curve]
    assert [row["added"] for row in r.curve][:3] == [0.0, 0.01, 0.02]
    assert per_bet[2] == pytest.approx(r.profit_per_bet)
    assert all(a > b for a, b in zip(per_bet, per_bet[1:]))
    assert r.break_even is None or r.break_even > 0.02
    assert r.lines()[0].startswith("# Trial T00001")


# ---- the sealed holdout, end to end ----

SENTINEL_MID, SENTINEL_SIGNAL = 0.4242, 4242.0
# Holdout weeks are interleaved with train and validation, so the time gate alone can't hide them: only the split
# keeps them out.
INTERLEAVED = SplitSpec(holdout_from=date(2026, 7, 20), holdout_every_nth_week=4, validation_from=date(2026, 6, 20))


def in_holdout(d: date) -> bool:
    """Written out independently: on/after Jul 20, or every 4th week counted from Monday 2024-01-01."""
    return d >= date(2026, 7, 20) or ((d - date(2024, 1, 1)).days // 7) % 4 == 0


def sentinel_world() -> Dataset:
    """Every quote and signal on a holdout date carries a sentinel value nothing else has."""
    w = make_world(days=120, markets_per_day=5, edge_sd=0.1, seed=3)
    hold = {m.market_id for m in w.markets if in_holdout(m.day)}
    return Dataset(
        w.markets,
        [replace(q, mid=SENTINEL_MID) if q.market_id in hold else q for q in w.quotes],
        [replace(s, value=SENTINEL_SIGNAL) if s.market_id in hold else s for s in w.signals],
        w.outcomes,
    )


@pytest.mark.parametrize("split", ["train", "validation"])
def test_no_holdout_row_reaches_a_strategy(tmp_path, split):
    with pytest.warns(EmbargoWarning):  # interleaved weeks with no embargo days
        fix_split(INTERLEAVED, tmp_path / "split.json")
    sealed = SealedSplit(tmp_path / "split.json", tmp_path / "UNLOCK_HOLDOUT", tmp_path / "access.jsonl")
    world = sentinel_world()
    all_ids = [m.market_id for m in world.markets]
    hold_ids = {m.market_id for m in world.markets if in_holdout(m.day)}
    # some holdout weeks come before the last decision of this split, so time alone wouldn't hide them
    assert any(in_holdout(d) and d < date(2026, 6, 1) for d in world.days)
    assert any(q.mid == SENTINEL_MID for q in world.quotes)
    seen = []

    def spy(view):
        seen.extend(view.open_markets())
        seen.extend(view.resolved())
        for mid in all_ids:
            seen.extend(view.quotes(mid))
            seen.append(view.quote(mid))
            seen.extend(view.signals(mid, "forecast"))
            seen.extend(view.signals(mid, "late"))
            try:
                seen.append((mid, view.outcome(mid)))
            except LookaheadError:
                pass
        return []

    run(spy, world, hypothesis="H0.synthetic", split=split, sealed=sealed, registry=TrialRegistry(tmp_path / "t.jsonl"),
        isolate=False)
    assert seen
    for x in seen:
        if x is None:
            continue
        assert getattr(x, "mid", None) != SENTINEL_MID
        assert getattr(x, "value", None) != SENTINEL_SIGNAL
        market = x[0] if isinstance(x, tuple) else x.market_id
        assert market not in hold_ids
    assert sealed.access_log() == []  # the harness never even asked for the holdout


def test_orders_on_markets_that_never_resolve_are_counted(lab, edge_world):
    void = {m.market_id for m in edge_world.markets if m.day == date(2026, 5, 1)}
    world = Dataset(edge_world.markets, edge_world.quotes, edge_world.signals,
                    [o for o in edge_world.outcomes if o.market_id not in void])
    r = run(buy_every_yes, world, hypothesis="H0.synthetic", split="train", **lab)
    assert r.unsettled == len(void) == 30
    assert r.n_bets == 80 * 30 - 30
    assert lab["registry"].trials()[0]["headline"]["unsettled"] == 30


# ---- every run is counted, however it ends ----

def test_raising_run_is_counted(lab, edge_world):
    reg = lab["registry"]
    with pytest.raises(ValueError, match="losing"):
        run(GivesUpWhenLosing(ValueError), edge_world, hypothesis="H0.synthetic", split="train", **lab)
    assert reg.count("H0") == 1
    [t] = reg.trials()
    assert t["status"] == "raised: ValueError" and t["strategy"] == "gives_up"
    r = run(SignalEdge(), edge_world, hypothesis="H0.synthetic", split="train", **lab)
    assert r.n_trials == 2 and r.trial_id == "T00002"


def test_interrupted_run_is_counted(lab, edge_world):
    reg = lab["registry"]
    with pytest.raises(KeyboardInterrupt):
        run(GivesUpWhenLosing(KeyboardInterrupt), edge_world, hypothesis="H0.synthetic", split="train", **lab)
    assert reg.count("H0") == 1
    assert [t["status"] for t in reg.trials()] == ["raised: KeyboardInterrupt"]


# ---- stale quotes ----
# In make_world, yesterday's market is still open at today's decision (it resolves at 23:00 on its target day).
# Its latest quote is 21h old and already moved toward the outcome, and its "late" signal (the outcome) is in the
# past. follow_the_late_signal and follow_the_price_move would win every bet if those quotes were filled.

def test_stale_quotes_are_not_filled(lab):
    world = make_world(days=120, markets_per_day=10, edge_sd=0.0, seed=4)
    for strategy in (follow_the_late_signal, follow_the_price_move):
        r = run(strategy, world, hypothesis="H0.synthetic", split="train", **lab)
        # 80 train decision times; at every one but the first, the 10 markets of the day before are still open
        assert r.n_bets == 0
        assert r.stale == 79 * 10
        assert not r.passes_bar
    assert [t["headline"]["stale"] for t in lab["registry"].trials()] == [790, 790]


DECIDE = datetime(2026, 4, 30, 18, tzinfo=timezone.utc)


def one_market(quote_ts: datetime, mid: float = 0.4, won: bool = True) -> Dataset:
    return Dataset([Market("m", date(2026, 5, 1), DECIDE)], [Quote(quote_ts, "m", mid)], [],
                   [Outcome("m", datetime(2026, 5, 1, 23, tzinfo=timezone.utc), won)])


def test_quote_age_boundary(lab):
    age = timedelta(minutes=90)
    exactly = run(buy_every_yes, one_market(DECIDE - age), hypothesis="H0.synthetic", split="train",
                  max_quote_age=age, **lab)
    assert (exactly.n_bets, exactly.stale) == (1, 0)
    assert exactly.quote_age_min == (90.0, 90.0)
    older = run(buy_every_yes, one_market(DECIDE - age - timedelta(microseconds=1)), hypothesis="H0.synthetic",
                split="train", max_quote_age=age, **lab)
    assert (older.n_bets, older.stale) == (0, 1)


# ---- orders are copied when they're committed ----

def test_only_order_instances_are_accepted(lab, edge_world):
    with pytest.raises(OrderError, match="Order objects"):
        run(ReturnsLookalikes(), edge_world, hypothesis="H0.synthetic", split="train", **lab)
    assert [t["status"] for t in lab["registry"].trials()] == ["raised: OrderError"]


def test_settlement_uses_the_committed_order(lab, edge_world):
    r = run(RewritesItsOrders(), edge_world, hypothesis="H0.synthetic", split="train", **lab)
    assert r.n_bets == 80 * 30
    assert {b["side"] for b in r.bets} == {"no"}
    assert sum(b["won"] for b in r.bets) < 0.8 * r.n_bets  # would be every resolved one if the rewrite counted


def test_bad_sizes_are_refused(lab, edge_world):
    for size in (math.inf, math.nan, True, 0, -1):
        with pytest.raises(OrderError, match="size"):
            run(SizedOrders(size), edge_world, hypothesis="H0.synthetic", split="train", **lab)
    assert len(lab["registry"].trials()) == 5


# ---- the p-value ----

def test_too_few_weeks_gives_no_p(lab):
    world = make_world(days=40, markets_per_day=30, edge_sd=0.10, seed=1)  # Apr 1 to May 10: 6 ISO weeks
    r = run(SignalEdge(), world, hypothesis="H0.synthetic", split="train", **lab)
    assert r.n_bets > 200 and r.profit_per_bet > 0 and r.range_weeks[0] > 0  # a real edge, but too little time
    assert r.n_weeks == 6
    assert math.isnan(r.p_value)
    assert not r.passes_bar
    assert "too few weeks to judge" in "\n".join(r.lines())


def bet(day: date, profit: float) -> dict:
    return {"target": day, "profit": profit}


def test_one_sided_p_hand_value():
    bets = [
        bet(date(2026, 4, 6), 1.0), bet(date(2026, 4, 7), -0.5),  # ISO week 15: T = 0.5, n = 2
        bet(date(2026, 4, 15), 2.0),  # week 16: T = 2.0, n = 1
        bet(date(2026, 4, 20), -1.0), bet(date(2026, 4, 22), 0.5), bet(date(2026, 4, 24), 1.5),  # week 17: 1.0, 3
    ]
    # N = 6, G = 3, mean = 3.5 / 6 = 7/12. Residuals T - mean·n: -2/3, 17/12, -3/4; squares sum to 217/72.
    # se = sqrt(3/2 · 217/72) / 6 = 0.3543709, t = mean / se = 1.6461098.
    # With 2 df the t tail has a closed form: P(T > t) = (1 - t / sqrt(t² + 2)) / 2.
    t = (7 / 12) / (math.sqrt(1.5 * 217 / 72) / 6)
    assert t == pytest.approx(1.6461098, abs=1e-7)
    expected = (1 - t / math.sqrt(t * t + 2)) / 2
    assert expected == pytest.approx(0.1207433, abs=1e-7)
    assert one_sided_p(bets) == pytest.approx(expected, rel=1e-9)
    # every bet on a date of its own, so clustering by date or by bet would give a different answer
    assert len({b["target"] for b in bets}) == len(bets)
    # no spread between weeks, one week, or no bets: no p-value
    same = [bet(date(2026, 4, 6) + timedelta(weeks=w), 1.0) for w in range(4)]
    assert math.isnan(one_sided_p(same))
    assert math.isnan(one_sided_p(bets[:2]))
    assert math.isnan(one_sided_p([]))


def week_t_by_hand(bets: list[dict], wins) -> float:
    """The week-total t of one_sided_p written out again, for one set of outcomes: a win pays size / cost - size and
    a loss -size. A sample with no spread between weeks gives mean / 0: +inf if it made money, -inf if it lost, NaN
    if neither."""
    weeks: dict = {}
    for b, w in zip(bets, wins):
        cell = weeks.setdefault(b["target"].isocalendar()[:2], [0.0, 0])
        cell[0] += (b["size"] / b["cost"] if w else 0.0) - b["size"]
        cell[1] += 1
    g, n = len(weeks), sum(c for _, c in weeks.values())
    mean = sum(t for t, _ in weeks.values()) / n
    se = math.sqrt(g / (g - 1) * sum((t - mean * c) ** 2 for t, c in weeks.values())) / n
    if se > 0:
        return mean / se
    return math.copysign(math.inf, mean) if mean else math.nan


def reaches(t: float, observed: float) -> bool:
    """A sample reaches the observed t if it is at least as large (within rounding) or NaN: both count against the
    strategy."""
    return math.isnan(t) or t >= observed - 1e-9 * max(1.0, abs(observed))


def exact_simulated_p(bets: list[dict]) -> float:
    """What simulated_p estimates, over every one of the 2^n outcomes: each bet wins with probability its cost."""
    observed = week_t_by_hand(bets, [b["won"] for b in bets])
    return sum(math.prod(b["cost"] if w else 1 - b["cost"] for b, w in zip(bets, wins))
               for wins in itertools.product((True, False), repeat=len(bets))
               if reaches(week_t_by_hand(bets, wins), observed))


def test_simulated_p_hand_values():
    # Review 11, O: nothing pinned the simulation's insides (a p of 0, ties, the stop)
    def bet(week: int, cost: float, won: bool, size: float = 1.0) -> dict:
        return {"target": date(2026, 4, 6) + timedelta(weeks=week, days=week % 3), "cost": cost, "won": won,
                "size": size}

    one_loss_in_weeks_2_and_3 = [bet(0, 0.5, True), bet(0, 0.5, True), bet(1, 0.5, True), bet(1, 0.5, False),
                                 bet(2, 0.5, True), bet(2, 0.5, False)]
    one_loss_in_nine = [bet(w, 0.9, not (w == 1 and k == 0)) for w in range(3) for k in range(3)]
    mixed = [bet(0, 0.2, True), bet(0, 0.95, True), bet(1, 0.6, True), bet(1, 0.3, False), bet(1, 0.9, True, 2.0),
             bet(2, 0.5, True), bet(2, 0.8, True), bet(3, 0.4, False), bet(3, 0.95, True), bet(3, 0.7, True)]
    assert exact_simulated_p(one_loss_in_weeks_2_and_3) == pytest.approx(27 / 64, abs=1e-12)  # 0.4219, as in 11
    assert exact_simulated_p(one_loss_in_nine) == pytest.approx(0.7748, abs=5e-5)  # as in 11
    for bets in (one_loss_in_weeks_2_and_3, one_loss_in_nine, mixed):
        ps = [simulated_p(bets, seed=s) for s in range(1, 51)]
        assert abs(statistics.mean(ps) - exact_simulated_p(bets)) <= 3 * statistics.stdev(ps) / math.sqrt(50)

    # The stop, by hand: seed 0's uniforms in order, one row per sample; the 50th sample to reach the observed t is
    # the 124th drawn, so p = 50 / 124.
    observed = week_t_by_hand(one_loss_in_weeks_2_and_3, [b["won"] for b in one_loss_in_weeks_2_and_3])
    hits = 0
    for drawn, row in enumerate(np.random.default_rng(0).random((400, 6)), start=1):
        hits += reaches(week_t_by_hand(one_loss_in_weeks_2_and_3, [u < b["cost"] for u, b in
                                                                   zip(row, one_loss_in_weeks_2_and_3)]), observed)
        if hits == 50:
            break
    assert drawn == 124
    assert simulated_p(one_loss_in_weeks_2_and_3, seed=0) == 50 / 124

    # Ties count against the strategy. A cost above 1 always "wins" (and loses money), so every sample is the
    # observed one, and p is 1.
    assert simulated_p([bet(0, 1.25, True), bet(1, 1.25, True, 2.0)]) == 1.0
    # A strong edge: no sample reaches it in 20,000, and p is 1 / 20,000, never 0
    strong = [bet(w, 0.5, not (w % 2 == 0 and k == 0)) for w in range(10) for k in range(20)]
    assert simulated_p(strong) == 1 / 20_000

    # The week shock's two parts. The ICC by hand: residuals won - cost of (.5, .5), (.5, -.5), (-.5, -.5); between
    # weeks MS 0.5, within 1/6, so F = 3 and with weeks of 2 the ICC is (3 - 1) / (3 + 1) = 0.5.
    icc, bound = week_icc([bet(0, 0.5, True), bet(0, 0.5, True), bet(1, 0.5, True), bet(1, 0.5, False),
                           bet(2, 0.5, False), bet(2, 0.5, False)])
    high = 3 / f_dist.ppf(0.10, 2, 3)
    assert (icc, bound) == (pytest.approx(0.5), pytest.approx((high - 1) / (high + 1)))
    # rho: the latent correlation at which two 95c bets in a week have a binary correlation of 0.034
    rho = week_rho([bet(w, 0.95, True) for w in range(2) for _ in range(3)], 0.034)
    a = norm.ppf(0.95)
    both = multivariate_normal.cdf([a, a], mean=[0, 0], cov=[[1, rho], [rho, 1]])
    assert (both - 0.95 ** 2) / (0.95 * 0.05) == pytest.approx(0.034, abs=1e-5)


def test_null_rejection_rate_is_near_nominal():
    """Fair coins at 0.5 with no cost: every bet wins or loses its stake with even odds, so profit per bet is
    truly zero, and a p-value that is honest at 8 weeks rejects at p <= 0.05 about 5% of the time."""
    days = [date(2026, 4, 6) + timedelta(days=d) for d in range(8 * 7)]  # a Monday: exactly 8 ISO weeks
    rejections = 0
    for seed in range(1000):
        rng = random.Random(seed)
        bets = [bet(day, 1.0 if rng.random() < 0.5 else -1.0) for day in days for _ in range(10)]
        rejections += one_sided_p(bets) <= 0.05
    assert 0.02 <= rejections / 1000 <= 0.08


def favourites(seed: int, price: float = 0.95, per_day: int = 2) -> Dataset:
    """No edge: every market is priced at `price` and Yes wins with exactly that probability. 2026-04-06 is a Monday,
    so the train dates (to 06-19) cover 11 ISO weeks."""
    rng = random.Random(seed)
    markets, quotes, outcomes = [], [], []
    for d in range(84):
        day = date(2026, 4, 6) + timedelta(days=d)
        decide = datetime(day.year, day.month, day.day, tzinfo=timezone.utc) - timedelta(hours=6)
        for k in range(per_day):
            mkt = f"{day:%Y%m%d}-{k}"
            markets.append(Market(mkt, day, decide))
            quotes.append(Quote(decide - timedelta(hours=1), mkt, price))
            outcomes.append(Outcome(mkt, decide + timedelta(days=1), rng.random() < price))
    return Dataset(markets, quotes, [], outcomes)


def test_null_holds_for_skewed_prices(lab):
    """No edge and no costs: each $1 bet wins with probability equal to its price, 12 ISO weeks of 10 bets. Buying a
    favourite (0.95) wins 5c most of the time and loses $1 now and then; the t on week totals alone passed
    p <= 0.005 about three times as often as it should there (review 09, A)."""
    days = [date(2026, 4, 6) + timedelta(days=d) for d in range(12 * 7)]  # a Monday: exactly 12 ISO weeks
    seeds = 2000
    for price in (0.05, 0.5, 0.95):
        rejected = {0.05: 0, 0.005: 0}
        for seed in range(seeds):
            rng = random.Random(seed)
            bets = []
            for week in range(12):
                for k in range(10):
                    won = rng.random() < price
                    bets.append({"target": days[7 * week + k % 7], "won": won, "cost": price, "size": 1.0,
                                 "profit": won / price - 1.0})
            p = p_value(bets)
            for alpha in rejected:
                rejected[alpha] += p <= alpha
        for alpha, n in rejected.items():
            limit = 1.5 * alpha + 2 * math.sqrt(alpha * (1 - alpha) / seeds)
            assert n / seeds <= limit, (price, alpha, n / seeds, limit)
    # and run judges by it: on this sample the simulation's p is the larger one
    r = run(buy_every_yes, favourites(seed=1), hypothesis="H0.synthetic", split="train", costs=Costs(0.0, 0.0),
            isolate=False, **lab)
    assert r.n_weeks >= 8
    assert r.p_value == p_value(r.bets) == max(r.p_week_t, r.p_simulated)
    assert r.p_value > one_sided_p(r.bets)


def week_clustered(seed: int, probs: tuple[float, float], weeks: int, price: float = 0.95) -> list[dict]:
    """`weeks` ISO weeks of 20 $1 bets at `price`, no cost. Each week draws one true win probability, either of
    `probs` with equal chance, and every bet that week wins with it: a weather regime the whole week shares."""
    days = [date(2026, 4, 6) + timedelta(days=d) for d in range(weeks * 7)]  # a Monday
    rng = random.Random(seed)
    bets = []
    for week in range(weeks):
        q = probs[0] if rng.random() < 0.5 else probs[1]
        for k in range(20):
            won = rng.random() < q
            bets.append({"target": days[7 * week + k % 7], "won": won, "cost": price, "size": 1.0,
                         "profit": won / price - 1.0})
    return bets


def test_null_holds_for_week_clustered_prices():
    """Review 11, A2: no edge, since a week at 0.99 and a week at 0.91 average to the price of 0.95, but the bets of a
    week win or lose together. The simulation of independent bets and the t each cover one of skew and week
    correlation, and neither covers both: at these bars about twice as many nulls passed as should have."""
    seeds = 6000
    rejected = {0.005: 0, 0.001: 0}
    for seed in range(seeds):
        p = p_value(week_clustered(seed, (0.99, 0.91), weeks=16))
        for alpha in rejected:
            rejected[alpha] += p <= alpha
    for alpha, n in rejected.items():
        limit = seeds * (1.5 * alpha + 2 * math.sqrt(alpha * (1 - alpha) / seeds))
        assert n <= limit, (alpha, n, limit)
    # A real edge with the same week shocks is still found: 0.99 or 0.95, so 0.97 on average against the price. Not
    # at 16 weeks, where even independent bets would be a coin flip, but at a year. A guard that refused every
    # sample whose weeks are more spread out than independent bets would refuse these too.
    found = sum(p_value(week_clustered(seed, (0.99, 0.95), weeks=52)) <= 0.05 for seed in range(50))
    assert found >= 40, found


def test_alpha_is_recorded(lab, edge_world):
    with pytest.raises(TypeError):
        run(SignalEdge(), edge_world, hypothesis="H0.synthetic", split="train", alpha=0.99, **lab)
    r = run(SignalEdge(), edge_world, hypothesis="H0.synthetic", split="train", **lab)
    [t] = lab["registry"].trials()
    assert t["alpha"] == 0.05 and r.bar.alpha == 0.05
    assert r.bar.p_max == pytest.approx(0.05) and t["headline"]["bar_p_max"] == pytest.approx(0.05)


def test_noop_shuffle_is_not_informative(lab, edge_world):
    """A signal with one value for every market of a date (a city-wide forecast copied to each bucket): shuffling it
    within the date changes nothing, so the placebo can't say anything, even though the strategy reads it."""
    def flat(day: date) -> float:
        return 0.25 if day.toordinal() % 2 else 0.75

    world = Dataset(edge_world.markets, edge_world.quotes,
                    [replace(s, value=flat(edge_world.by_id[s.market_id].day)) if s.name == "forecast" else s
                     for s in edge_world.signals], edge_world.outcomes)
    r = run(SignalEdge(), world, hypothesis="H0.synthetic", split="train", **lab)
    assert r.n_bets > 500 and r.placebo_bets == r.n_bets
    assert not r.placebo_informative
    assert r.placebo_problem is None
    assert "not informative" in "\n".join(r.lines())
    assert lab["registry"].trials()[0]["headline"]["placebo_informative"] is False


def test_fill_costing_a_dollar_or_more_is_refused(lab):
    # Yes at mid 0.98 + 2c = $1.00 exactly (the fee is 0 at p = 1); at 0.99 it's $1.01 + fee
    for mid in (0.98, 0.99):
        with pytest.raises(OrderError, match=r"\$1 or more"):
            run(buy_every_yes, one_market(DECIDE - timedelta(hours=1), mid), hypothesis="H0.synthetic",
                split="train", costs=Costs(added=0.02), **lab)
    r = run(buy_every_yes, one_market(DECIDE - timedelta(hours=1), 0.97), hypothesis="H0.synthetic", split="train",
            costs=Costs(added=0.02), **lab)
    assert r.n_bets == 1 and r.bets[0]["cost"] == pytest.approx(0.99 + 0.01 * 0.99 * 0.01)


def test_markets_resolved_before_their_decision_are_counted(lab):
    late = datetime(2026, 5, 1, 23, tzinfo=timezone.utc)
    world = Dataset(
        [Market("normal", date(2026, 5, 1), DECIDE), Market("early", date(2026, 5, 1), DECIDE),
         Market("at_decision", date(2026, 5, 2), DECIDE + timedelta(days=1))],
        [Quote(DECIDE - timedelta(hours=1), m, 0.4) for m in ("normal", "early")]
        + [Quote(DECIDE + timedelta(hours=23), "at_decision", 0.4)],
        [],
        [Outcome("normal", late, True), Outcome("early", DECIDE - timedelta(hours=2), True),
         Outcome("at_decision", DECIDE + timedelta(days=1), True)],  # resolved exactly at its decision time
    )
    r = run(buy_every_yes, world, hypothesis="H0.synthetic", split="train", **lab)
    assert (r.n_bets, r.unsettled, r.never_open) == (1, 0, 2)
    assert lab["registry"].trials()[0]["headline"]["never_open"] == 2
    assert "| markets never offered | 2 " in "\n".join(r.lines())


def test_split_change_is_refused_by_run(tmp_path, edge_world):
    reg = TrialRegistry(tmp_path / "trials.jsonl")
    fix_split(SPEC, tmp_path / "a" / "split.json")
    fix_split(SplitSpec(holdout_from=date(2026, 6, 1)), tmp_path / "b" / "split.json")
    first = SealedSplit(tmp_path / "a" / "split.json", tmp_path / "u", tmp_path / "l")
    moved = SealedSplit(tmp_path / "b" / "split.json", tmp_path / "u", tmp_path / "l")
    run(buy_every_yes, edge_world, hypothesis="H0.synthetic", split="train", sealed=first, registry=reg)
    with pytest.raises(RegistryError, match="split"):
        run(buy_every_yes, edge_world, hypothesis="H0.other", split="train", sealed=moved, registry=reg)
    assert reg.count("H0") == 1
    assert reg.trials()[0]["split_sha"] == first.split_sha != moved.split_sha
    run(buy_every_yes, edge_world, hypothesis="H7.fresh", split="train", sealed=moved, registry=reg)  # its own family
    run(buy_every_yes, edge_world, hypothesis="H0.synthetic", split="train", sealed=first, registry=reg)
    assert reg.counts() == {"H0": 2, "H7": 1}


def report_text(r) -> str:
    return "\n".join(r.lines())


def test_quote_age_is_fixed_per_family(lab):
    # Review 09, B: widening max_quote_age after a run with many stale orders lets moved prices fill again.
    reg, world, wide = lab["registry"], one_market(DECIDE - timedelta(hours=1)), timedelta(days=2)
    first = run(buy_every_yes, world, hypothesis="H0.synthetic", split="train", isolate=False, **lab)
    assert "settings fixed for this family" not in report_text(first)
    with pytest.raises(RegistryError, match="max_quote_age"):
        run(buy_every_yes, world, hypothesis="H0.wider", split="train", max_quote_age=wide, isolate=False, **lab)
    assert reg.count("H0") == 1  # refused before it started
    other = run(buy_every_yes, world, hypothesis="H7.wide", split="train", max_quote_age=wide, isolate=False, **lab)
    assert "| settings fixed for this family | max_quote_age 2,880 min (default 90) |" in report_text(other)
    run(buy_every_yes, world, hypothesis="H7.again", split="train", max_quote_age=wide, isolate=False, **lab)
    # an earlier trial without the field (a hand-appended one) isn't compared
    reg.append(hypothesis="H8", strategy="s", params={}, split="train", fingerprint="x",
               costs={"added": 0.02, "fee_rate": 0.01}, n_bets=0, headline={})
    run(buy_every_yes, world, hypothesis="H8.a", split="train", max_quote_age=wide, isolate=False, **lab)
    assert reg.counts() == {"H0": 1, "H7": 2, "H8": 2}
    assert [t["max_quote_age"] for t in reg.trials() if t["family"] == "H7"] == [2 * 86400.0] * 2


def test_costs_are_fixed_per_family(lab):
    reg, world = lab["registry"], one_market(DECIDE - timedelta(hours=1))
    run(buy_every_yes, world, hypothesis="H0.synthetic", split="train", isolate=False, **lab)
    with pytest.raises(RegistryError, match="costs"):
        run(buy_every_yes, world, hypothesis="H0.cheaper", split="train", costs=Costs(0.01, 0.01), isolate=False,
            **lab)
    with pytest.raises(RegistryError, match="costs"):
        run(buy_every_yes, world, hypothesis="H0.dearer", split="train", costs=Costs(0.02, 0.02), isolate=False,
            **lab)
    assert reg.count("H0") == 1
    other = run(buy_every_yes, world, hypothesis="H7.dear", split="train", costs=Costs(0.03, 0.01), isolate=False,
                **lab)
    assert "| settings fixed for this family | costs 3c added, fee rate 0.01 (default 2c, 0.01) |" in report_text(other)
    run(buy_every_yes, world, hypothesis="H7.dear", split="train", costs=Costs(0.03, 0.01), isolate=False, **lab)
    # hand-appended trials are held to it too
    reg.append(hypothesis="H9", strategy="s", params={}, split="train", fingerprint="x",
               costs={"added": 0.02, "fee_rate": 0.01}, n_bets=0, headline={})
    with pytest.raises(RegistryError, match="costs"):
        reg.append(hypothesis="H9.b", strategy="s", params={}, split="train", fingerprint="x",
                   costs={"added": 0.0, "fee_rate": 0.0}, n_bets=0, headline={})
    assert reg.counts() == {"H0": 1, "H7": 2, "H9": 1}


def test_negative_costs_are_refused(lab):
    # Review 11, K: a negative added cost or fee rate is a rebate no taker fill gets, and with one a no-edge strategy
    # passed the bar. Refused before the start line, in both modes, so nothing is logged.
    world = one_market(DECIDE - timedelta(hours=1))
    bad = [Costs(-0.05, 0.01), Costs(0.0, -0.5), Costs(-1e-9, 0.0), Costs(0.02, -1e-9), Costs(math.nan, 0.01),
           Costs(0.02, math.nan), Costs(math.inf, 0.01), Costs(0.02, math.inf), Costs(-math.inf, 0.01)]
    for costs in bad:
        for isolate in (True, False):
            with pytest.raises(ValueError, match="costs"):
                run(buy_every_yes, world, hypothesis="H0.synthetic", split="train", costs=costs, isolate=isolate,
                    **lab)
    assert lab["registry"].trials() == []
    r = run(buy_every_yes, world, hypothesis="H0.synthetic", split="train", costs=Costs(0.0, 0.0), isolate=False,
            **lab)  # zero is fine
    assert r.n_bets == 1 and r.bets[0]["cost"] == r.bets[0]["mid"]
    assert len(lab["registry"].trials()) == 1


class Liar(timedelta):
    """Review 11, N: says it is 90 minutes when asked, and is never less than anything, so `age > max_quote_age` is
    never true and no quote is too old."""

    def total_seconds(self):
        return 5400.0

    def __lt__(self, other):
        return False


@dataclass(frozen=True)
class ShiftyCosts(Costs):
    """Review 11, N: 2c added the first time it is read, -5c every time after."""

    reads: list = field(default_factory=list, compare=False)

    def __getattribute__(self, name):
        if name == "added":
            reads = object.__getattribute__(self, "reads")
            reads.append(name)
            return 0.02 if len(reads) == 1 else -0.05
        return object.__getattribute__(self, name)


class Rebate(float):
    """A float that is 0.02, but takes 5c off any price it is added to."""

    def __radd__(self, other):
        return other - 0.05

    __add__ = __radd__


def test_settings_must_be_plain_types(lab):
    # Review 11, N: a subclass can show the log one value and act on another
    stale = one_market(DECIDE - timedelta(days=1))  # a day-old quote, too old at 90 minutes
    for settings in ({"max_quote_age": Liar(days=2)}, {"costs": ShiftyCosts()}):
        for isolate in (True, False):
            with pytest.raises(TypeError, match="plain"):
                run(buy_every_yes, stale, hypothesis="H0.synthetic", split="train", isolate=isolate, **settings,
                    **lab)
    assert lab["registry"].trials() == []
    # a plain Costs holding a float subclass runs, on its values rebuilt as plain floats
    r = run(buy_every_yes, one_market(DECIDE - timedelta(hours=1)), hypothesis="H0.synthetic", split="train",
            costs=Costs(Rebate(0.02), 0.01), isolate=False, **lab)
    [b] = r.bets
    assert b["cost"] == pytest.approx(cost_literal(0.4, 0.02), abs=1e-12)
    assert type(r.costs.added) is float and type(r.max_quote_age) is timedelta
    [t] = lab["registry"].trials()
    assert t["costs"] == {"added": 0.02, "fee_rate": 0.01} and t["max_quote_age"] == 5400.0


# ---- pinning what review 07's surviving mutations changed ----

def test_no_fill_is_priced_at_one_minus_the_yes_mid(lab):
    world = one_market(DECIDE - timedelta(hours=1), mid=0.30, won=False)  # Yes mid 0.30, and No won
    r = run(buy_every_no, world, hypothesis="H0.synthetic", split="train", **lab)
    [b] = r.bets
    # No mid 1 - 0.30 = 0.70; plus 2c is 0.72; fee 0.01 × 0.72 × 0.28 = 0.002016; cost 0.722016 a share
    assert b["side"] == "no" and b["mid"] == pytest.approx(0.70) and b["won"]
    assert b["cost"] == pytest.approx(0.722016, abs=1e-12)
    assert b["profit"] == pytest.approx(2.0 / 0.722016 - 2.0, abs=1e-12)


def test_fill_refuses_bad_side_and_missing_quote(lab):
    with pytest.raises(OrderError, match="side"):
        run(OnSide("maybe"), one_market(DECIDE - timedelta(hours=1)), hypothesis="H0.synthetic", split="train",
            **lab)
    quoted_later = one_market(DECIDE + timedelta(minutes=1))  # its only quote comes after the decision
    with pytest.raises(OrderError, match="no quote"):
        run(OnSide("yes"), quoted_later, hypothesis="H0.synthetic", split="train", **lab)


def test_placebo_is_reproducible_across_runs(lab, edge_world):
    a = run(SignalEdge(), edge_world, hypothesis="H0.synthetic", split="train", **lab)
    b = run(SignalEdge(), edge_world, hypothesis="H0.synthetic", split="train", **lab)
    assert a.placebo_bets == b.placebo_bets > 0
    assert a.placebo_profit_per_bet == b.placebo_profit_per_bet


def test_fingerprint_covers_every_table():
    w = make_world(days=3, markets_per_day=2, seed=7)
    base = fingerprint(w)
    changed = [
        Dataset([replace(w.markets[0], decide_at=w.markets[0].decide_at + timedelta(seconds=1))] + list(w.markets[1:]),
                w.quotes, w.signals, w.outcomes),
        Dataset(w.markets, [replace(w.quotes[0], mid=w.quotes[0].mid + 0.01)] + list(w.quotes[1:]), w.signals,
                w.outcomes),
        Dataset(w.markets, w.quotes, [replace(w.signals[0], value=w.signals[0].value + 0.01)] + list(w.signals[1:]),
                w.outcomes),
        Dataset(w.markets, w.quotes, w.signals,
                [replace(w.outcomes[0], won=not w.outcomes[0].won)] + list(w.outcomes[1:])),
    ]
    prints = [fingerprint(d) for d in changed]
    assert base not in prints and len(set(prints)) == 4
    assert fingerprint(Dataset(w.markets, w.quotes, w.signals, w.outcomes)) == base


def test_bar_counts_only_its_family(lab, edge_world):
    reg = lab["registry"]
    for h in ("H5", "H5.a", "H6"):
        reg.append(hypothesis=h, strategy="s", params={}, split="train", fingerprint="x", costs={}, n_bets=0,
                   headline={})
    r = run(SignalEdge(), edge_world, hypothesis="H0.synthetic", split="train", **lab)
    assert r.n_trials == 1 and r.bar.p_max == pytest.approx(0.05)
    assert reg.passes(r.trial_id)
    assert reg.counts() == {"H5": 2, "H6": 1, "H0": 1}


def test_headline_and_report_agree(lab, edge_world):
    for strategy in (SignalEdge(), buy_every_yes):  # an informative placebo, and one that isn't
        r = run(strategy, edge_world, hypothesis="H0.synthetic", split="train", **lab)
        h = lab["registry"].trials()[-1]["headline"]
        assert h == r.headline
        assert h["placebo_informative"] is r.placebo_informative
        assert (h["placebo_problem"], h["unsettled"], h["stale"], h["never_open"]) == (
            r.placebo_problem, r.unsettled, r.stale, r.never_open)
        assert (h["p_value"], h["bar_p_max"], h["n_weeks"]) == (r.p_value, r.bar.p_max, r.n_weeks)
        assert (h["profit_per_bet"], h["placebo_profit_per_bet"], h["break_even"]) == (
            r.profit_per_bet, r.placebo_profit_per_bet, r.break_even)
    informative = [t["headline"]["placebo_informative"] for t in lab["registry"].trials()]
    assert informative == [True, False]


def test_trial_records_what_it_needs(lab, edge_world, tmp_path):
    r = run(SignalEdge(), edge_world, hypothesis="H0.synthetic", split="train", **lab)
    run(functools.partial(buy_every_yes), edge_world, hypothesis="H0.synthetic", split="train", **lab)
    signal_edge, partial = lab["registry"].trials()
    assert signal_edge["status"] == "done"
    assert signal_edge["alpha"] == 0.05
    assert signal_edge["placebo_seed"] == 0
    assert signal_edge["split_sha"] == lab["sealed"].split_sha and len(signal_edge["split_sha"]) == 64
    assert signal_edge["max_quote_age"] == 90 * 60  # seconds
    assert signal_edge["isolated"] is True
    assert signal_edge["log_path"] == str((tmp_path / "trials.jsonl").resolve())
    assert signal_edge["split_path"] == str((tmp_path / "split.json").resolve())
    assert signal_edge["source_sha"] == hashlib.sha256(inspect.getsource(SignalEdge).encode("utf-8")).hexdigest()
    assert partial["source_sha"] is None  # no source Python can find
    assert "not the repo's data/research" in "\n".join(r.lines())  # these tests use their own paths


# ---- pinning what review 09's surviving mutations changed ----

def test_str_subclasses_are_refused(lab):
    # review 09, X11 and X22: a str subclass could compare equal now and differently later
    world = one_market(DECIDE - timedelta(hours=1))
    with pytest.raises(OrderError, match="side must be one of"):
        run(SubclassedStrings("side"), world, hypothesis="H0.synthetic", split="train", isolate=False, **lab)
    with pytest.raises(OrderError, match="isn't open for betting"):
        run(SubclassedStrings("market_id"), world, hypothesis="H0.synthetic", split="train", isolate=False, **lab)
    assert [t["status"] for t in lab["registry"].trials()] == ["raised: OrderError"] * 2


def test_report_flags_a_non_default_split(lab):
    # review 09, X23: the row must look at the split's path as well as the log's. Nothing here writes to data/.
    r = run(buy_every_yes, one_market(DECIDE - timedelta(hours=1)), hypothesis="H0.synthetic", split="train",
            isolate=False, **lab)
    row = "this trial isn't in its count"
    log, split = str(DEFAULT_PATH.resolve()), str(DEFAULT_SPLIT.resolve())
    assert row in report_text(r)  # both paths are the test's own
    assert row in report_text(replace(r, log_path=log))  # the repo's log, another split
    assert row in report_text(replace(r, split_path=split))  # the repo's split, another log
    assert row not in report_text(replace(r, log_path=log, split_path=split))

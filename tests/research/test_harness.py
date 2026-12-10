import math
from collections import Counter
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest

from pmscan.research.harness import run, shuffle_signals
from pmscan.research.holdout import SealedSplit, SplitSpec, fix_split
from pmscan.research.strategy import Costs, Dataset, LookaheadError, Market, Order, OrderError, Outcome, Quote
from pmscan.research.synthetic import SignalEdge, buy_every_yes, make_world
from pmscan.research.trials import TrialRegistry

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
        run(peeker, edge_world, hypothesis="H0.synthetic", split="train", **lab)
    assert [t["status"] for t in lab["registry"].trials()] == ["raised: LookaheadError"]


def test_reading_an_outcome_before_commit_raises(lab, edge_world):
    def cheat(view):
        return [Order(m.market_id, "yes" if view.outcome(m.market_id) else "no", 2.0) for m in view.open_markets()]

    with pytest.raises(LookaheadError, match="hasn't resolved"):
        run(cheat, edge_world, hypothesis="H0.synthetic", split="train", **lab)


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

    run(looker, edge_world, hypothesis="H0.synthetic", split="train", **lab)
    assert seen == Counter({"late": 0, "future quotes": 0})


def test_past_outcomes_are_readable(lab, edge_world):
    counts = []

    def historian(view):
        counts.append(len(view.resolved()))
        return []

    run(historian, edge_world, hypothesis="H0.synthetic", split="train", **lab)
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

    r = run(strat, edge_world, hypothesis="H0.synthetic", split="validation", **lab)
    assert r.n_bets > 0
    assert all(date(2026, 6, 20) <= b["target"] < HOLDOUT_FROM for b in r.bets)
    assert history[0] >= 79 * 30  # every train date resolved before the first validation decision


def test_order_on_a_market_that_isnt_open_raises(lab, edge_world):
    def stale(view):
        done = view.resolved()
        return [Order(done[0].market_id, "yes", 2.0)] if done else []

    with pytest.raises(OrderError, match="isn't open"):
        run(stale, edge_world, hypothesis="H0.synthetic", split="train", **lab)


def test_price_only_strategy_gets_an_identical_placebo(lab, edge_world):
    def cheap_yes(view):
        return [Order(m.market_id, "yes", 2.0) for m in view.open_markets()
                if m.decide_at == view.t and view.quote(m.market_id).mid < 0.3]

    r = run(cheap_yes, edge_world, hypothesis="H0.synthetic", split="train", **lab)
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

    run(spy, world, hypothesis="H0.synthetic", split=split, sealed=sealed, registry=TrialRegistry(tmp_path / "t.jsonl"))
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

class GivesUpWhenLosing:
    """Bets, then raises at a later decision: the kind of run a strategy (or a person at Ctrl-C) would like to
    drop from the count."""

    name = "gives_up"

    def __init__(self, error: type[BaseException]):
        self.error = error
        self.decisions = 0

    def __call__(self, view):
        self.decisions += 1
        if self.decisions == 10:
            raise self.error("losing, stop")
        return buy_every_yes(view)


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
# past. Both strategies below would win every bet if those quotes were filled.

def follow_the_late_signal(view):
    for m in view.open_markets():
        late = view.signals(m.market_id, "late")
        if m.decide_at < view.t and late:
            yield Order(m.market_id, "yes" if late[-1].value > 0.5 else "no", 2.0)


def follow_the_price_move(view):
    for m in view.open_markets():
        if m.decide_at < view.t:
            before = view.quotes(m.market_id, until=m.decide_at)[-1]
            yield Order(m.market_id, "yes" if view.quote(m.market_id).mid > before.mid else "no", 2.0)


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


def one_market(quote_ts: datetime, mid: float = 0.4) -> Dataset:
    return Dataset([Market("m", date(2026, 5, 1), DECIDE)], [Quote(quote_ts, "m", mid)], [],
                   [Outcome("m", datetime(2026, 5, 1, 23, tzinfo=timezone.utc), True)])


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

class ReturnsLookalikes:
    """Returns objects that look like orders but aren't Order."""

    def __call__(self, view):
        from types import SimpleNamespace
        return [SimpleNamespace(market_id=m.market_id, side="yes", size=2.0) for m in view.open_markets()
                if m.decide_at == view.t]


def test_only_order_instances_are_accepted(lab, edge_world):
    with pytest.raises(OrderError, match="Order objects"):
        run(ReturnsLookalikes(), edge_world, hypothesis="H0.synthetic", split="train", **lab)
    assert [t["status"] for t in lab["registry"].trials()] == ["raised: OrderError"]


class RewritesItsOrders:
    """Buys No on every market, keeps the Order objects, and once a market has resolved flips the kept order to
    the side that won. Nothing private is touched: the outcome is public by then."""

    def __init__(self):
        self.kept = {}

    def __call__(self, view):
        for o in view.resolved():
            if o.market_id in self.kept:
                object.__setattr__(self.kept.pop(o.market_id), "side", "yes" if o.won else "no")
        orders = [Order(m.market_id, "no", 2.0) for m in view.open_markets() if m.decide_at == view.t]
        self.kept.update((o.market_id, o) for o in orders)
        return orders


def test_settlement_uses_the_committed_order(lab, edge_world):
    r = run(RewritesItsOrders(), edge_world, hypothesis="H0.synthetic", split="train", **lab)
    assert r.n_bets == 80 * 30
    assert {b["side"] for b in r.bets} == {"no"}
    assert sum(b["won"] for b in r.bets) < 0.8 * r.n_bets  # would be every resolved one if the rewrite counted


class SizedOrders:
    def __init__(self, size):
        self.size = size

    def __call__(self, view):
        return [Order(m.market_id, "yes", self.size) for m in view.open_markets() if m.decide_at == view.t]


def test_bad_sizes_are_refused(lab, edge_world):
    for size in (math.inf, math.nan, True, 0, -1):
        with pytest.raises(OrderError, match="size"):
            run(SizedOrders(size), edge_world, hypothesis="H0.synthetic", split="train", **lab)
    assert len(lab["registry"].trials()) == 5

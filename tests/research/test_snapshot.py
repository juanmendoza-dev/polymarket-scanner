from datetime import date, datetime, timedelta, timezone

import pytest

from pmscan.research.strategy import (
    Costs,
    Dataset,
    LookaheadError,
    Market,
    Outcome,
    Quote,
    Signal,
    View,
)

UTC = timezone.utc
T = datetime(2026, 6, 1, 18, tzinfo=UTC)
TICK = timedelta(microseconds=1)


def world() -> Dataset:
    a = Market("a", date(2026, 6, 2), T)
    b = Market("b", date(2026, 6, 1), T - timedelta(days=1))
    later = Market("later", date(2026, 6, 3), T + timedelta(days=1))
    quotes = [Quote(T - timedelta(hours=1), "a", 0.40), Quote(T, "a", 0.41), Quote(T + TICK, "a", 0.99),
              Quote(T - timedelta(days=1), "b", 0.5)]
    signals = [Signal(T - timedelta(hours=2), "a", "forecast", 0.6), Signal(T, "a", "forecast", 0.61),
               Signal(T + timedelta(hours=4), "a", "forecast", 1.0)]
    outcomes = [Outcome("b", T, True), Outcome("a", T + timedelta(hours=30), False),
                Outcome("later", T + timedelta(days=2), True)]
    return Dataset([a, b, later], quotes, signals, outcomes)


def view(t=T, bettable=("a", "b", "later")) -> View:
    return View(world(), t, Costs(), frozenset(bettable))


def test_data_at_exactly_t_is_known():
    v = view()
    assert v.quote("a").mid == 0.41
    assert [s.value for s in v.signals("a", "forecast")] == [0.6, 0.61]
    assert v.outcome("b") is True  # resolved exactly at t
    assert [o.market_id for o in v.resolved()] == ["b"]


def test_data_one_tick_after_t_is_not():
    v = view(T - TICK)
    assert v.quote("a").mid == 0.40
    assert [s.value for s in v.signals("a", "forecast")] == [0.6]
    with pytest.raises(LookaheadError):
        v.outcome("b")
    assert v.resolved() == ()


@pytest.mark.parametrize("ask", [
    lambda v: v.quotes("a", until=T + TICK),
    lambda v: v.signals("a", "forecast", until=T + timedelta(hours=4)),
    lambda v: v.resolved(until=T + timedelta(days=3)),
])
def test_asking_past_t_raises(ask):
    with pytest.raises(LookaheadError):
        ask(view())


def test_asking_up_to_an_earlier_time_is_fine():
    v = view()
    assert [q.mid for q in v.quotes("a", until=T - timedelta(minutes=30))] == [0.40]


def test_open_outcome_raises():
    with pytest.raises(LookaheadError, match="hasn't resolved"):
        view().outcome("a")
    with pytest.raises(LookaheadError):
        view().outcome("unknown")


def test_open_markets_are_listed_unresolved_and_bettable():
    assert [m.market_id for m in view().open_markets()] == ["a"]  # b resolved at t, later not listed yet
    assert [m.market_id for m in view(T - TICK).open_markets()] == ["b"]
    assert view(bettable=("b",)).open_markets() == ()


def test_everything_returned_is_immutable():
    v = view()
    qs = v.quotes("a")
    assert isinstance(qs, tuple)
    with pytest.raises(AttributeError):
        qs[0].mid = 0.0
    assert isinstance(v.open_markets(), tuple) and isinstance(v.resolved(), tuple)


def test_unknown_market_gives_nothing():
    v = view()
    assert v.quotes("zzz") == () and v.quote("zzz") is None and v.signals("zzz", "forecast") == ()


def test_costs_match_the_weather_formula():
    # 0.40 mid + 2c, fee 0.01 × 0.42 × 0.58
    assert Costs().per_share(0.40) == pytest.approx(0.42 + 0.01 * 0.42 * 0.58)
    assert Costs(added=0.0, fee_rate=0.0).per_share(0.4) == pytest.approx(0.4)


def test_restrict_keeps_only_those_days():
    d = world().restrict([date(2026, 6, 2)])
    assert [m.market_id for m in d.markets] == ["a"]
    assert {q.market_id for q in d.quotes} == {"a"}
    assert [o.market_id for o in d.outcomes] == ["a"]


def test_signal_counter_cannot_be_faked():
    v = view()
    assert v.signal_reads == 0
    assert v.signals("a", "nonexistent") == ()
    assert v.signal_reads == 0  # asking for nothing counts nothing
    v.signals("a", "forecast")
    assert v.signal_reads == 2  # two signals handed out
    with pytest.raises(AttributeError):
        v.signal_reads = 0
    with pytest.raises(AttributeError):
        View(world(), T, Costs(), frozenset()).signal_reads = 1
    assert v.signal_reads == 2


def test_quotes_outside_0_1_are_refused():
    a = Market("a", date(2026, 6, 2), T)
    for mid in (0.0, 1.0, -0.1, 1.2, float("nan")):
        with pytest.raises(ValueError, match="between 0 and 1"):
            Dataset([a], [Quote(T, "a", mid)], [], [])
    assert Dataset([a], [Quote(T, "a", 0.001), Quote(T + TICK, "a", 0.999)], [], []).quotes


def test_asking_up_to_exactly_t_is_fine():
    v = view()
    assert [q.mid for q in v.quotes("a", until=T)] == [0.40, 0.41]
    assert [s.value for s in v.signals("a", "forecast", until=T)] == [0.6, 0.61]
    assert [o.market_id for o in v.resolved(until=T)] == ["b"]


def test_dataset_refuses_naive_datetimes():
    naive = datetime(2026, 6, 1, 18)
    a = Market("a", date(2026, 6, 2), T)
    cases = [
        ([Market("a", date(2026, 6, 2), naive)], [], [], []),
        ([a], [Quote(naive, "a", 0.4)], [], []),
        ([a], [], [Signal(naive, "a", "forecast", 0.6)], []),
        ([a], [], [], [Outcome("a", naive, True)]),
    ]
    for markets, quotes, signals, outcomes in cases:
        with pytest.raises(ValueError, match="time zone"):
            Dataset(markets, quotes, signals, outcomes)
    other_zone = timezone(timedelta(hours=-5))
    assert Dataset([Market("a", date(2026, 6, 2), T.astimezone(other_zone))], [], [], []).markets


def test_dataset_refuses_duplicates():
    a, b = Market("a", date(2026, 6, 2), T), Market("b", date(2026, 6, 1), T)
    with pytest.raises(ValueError, match="unique"):
        Dataset([a, b, Market("a", date(2026, 6, 3), T)], [], [], [])
    with pytest.raises(ValueError, match="only one outcome"):
        Dataset([a], [], [], [Outcome("a", T, True), Outcome("a", T + TICK, False)])
    unknown = [([Quote(T, "zzz", 0.4)], [], []), ([], [Signal(T, "zzz", "f", 1.0)], []),
               ([], [], [Outcome("zzz", T, True)])]
    for rows in unknown:
        with pytest.raises(ValueError, match="isn't one of the markets"):
            Dataset([a, b], *rows)

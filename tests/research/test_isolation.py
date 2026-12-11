"""State outside the strategy object (class attributes, module globals, closures) must not carry from one pass to
the next, or from one trial to the next. By default each pass runs in a fresh interpreter."""

import os
import threading
from dataclasses import replace
from datetime import date, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pytest

import research_strategies as rs
from pmscan.research.harness import run
from pmscan.research.holdout import SealedSplit, SplitSpec, fix_split
from pmscan.research.strategy import Dataset, Order
from pmscan.research.synthetic import SignalEdge, buy_every_yes, make_world
from pmscan.research.trials import TrialRegistry

SPEC = SplitSpec(holdout_from=date(2026, 7, 20), validation_from=date(2026, 6, 20))  # 80 train dates


@pytest.fixture
def lab(tmp_path):
    fix_split(SPEC, tmp_path / "split.json")
    sealed = SealedSplit(tmp_path / "split.json", tmp_path / "UNLOCK_HOLDOUT", tmp_path / "access.jsonl")
    return {"sealed": sealed, "registry": TrialRegistry(tmp_path / "trials.jsonl")}


@pytest.fixture(scope="module")
def world():
    return make_world(days=120, markets_per_day=10, edge_sd=0.0, seed=5)


def test_class_level_state_does_not_reach_the_placebo(lab, world):
    r = run(rs.OncePerMarket(), world, hypothesis="H0.synthetic", split="train", **lab)
    assert r.n_bets == 80 * 10
    assert r.placebo_bets == r.n_bets
    assert r.placebo_problem is None
    assert rs.OncePerMarket.seen == set()  # it never ran in this process


def test_module_cache_does_not_carry_to_the_next_trial(lab, world):
    first = run(rs.bet_on_known_outcomes, world, hypothesis="H0.synthetic", split="train", **lab)
    second = run(rs.bet_on_known_outcomes, world, hypothesis="H0.synthetic", split="train", **lab)
    assert (first.n_bets, first.placebo_bets, second.n_bets) == (0, 0, 0)
    assert not second.passes_bar
    assert rs.KNOWN_OUTCOMES == {}


def test_placebo_with_no_bets_is_flagged(lab):
    edge = make_world(days=120, markets_per_day=30, edge_sd=0.10, seed=1)
    seen = set()
    inner = SignalEdge()

    def once(view):  # a closure: `seen` is shared by both passes when they run in one process
        fresh = {m.market_id for m in view.open_markets() if m.market_id not in seen}
        seen.update(fresh)
        return [o for o in inner(view) if o.market_id in fresh]

    with pytest.raises(TypeError, match="isolate=False"):
        run(once, edge, hypothesis="H0.synthetic", split="train", **lab)  # can't be sent to a fresh process
    assert lab["registry"].trials() == []  # refused before it started, so it never ran

    r = run(once, edge, hypothesis="H0.synthetic", split="train", isolate=False, **lab)
    assert r.n_bets > 500 and r.placebo_bets == 0
    assert "placebo made no bets" in r.placebo_problem
    assert r.p_value <= r.bar.p_max  # it would pass on its p-value alone
    assert not r.passes_bar
    text = "\n".join(r.lines())
    assert "placebo made no bets" in text and "isolated: false" in text
    t = lab["registry"].trials()[0]
    assert t["isolated"] is False and t["headline"]["placebo_problem"] == r.placebo_problem


def test_strategy_holding_a_dataset_is_refused(lab, world):
    # review 09, C: refused in both modes, before the start line, so no trial is logged
    outcomes = {"by_market": {o.market_id: o for o in world.outcomes}}
    for isolate in (True, False):
        for held in (world, outcomes):
            with pytest.raises(TypeError, match="holds data of its own"):
                run(rs.CarriesData(held), world, hypothesis="H0.synthetic", split="train", isolate=isolate, **lab)

    def closure(view):  # in-process, the dry run also looks at what a closure captured
        return [] if world is None else []

    with pytest.raises(TypeError, match=r"holds data of its own \(a Dataset\)"):
        run(closure, world, hypothesis="H0.synthetic", split="train", isolate=False, **lab)
    assert lab["registry"].trials() == []
    run(rs.CarriesData([1, 2]), world, hypothesis="H0.synthetic", split="train", isolate=False, **lab)  # plain values
    assert len(lab["registry"].trials()) == 1


def test_in_process_dry_run_sees_past_a_lambda(lab, world):
    # Review 11, M: in process, the check stopped at the first thing it couldn't pickle, so data held behind it
    # reached the run. Each holder here puts something unpicklable first.
    class Local:  # a class defined in a function can't be pickled either
        pass

    local = Local()
    local.history = world
    cached = lambda m: m.market_id  # noqa: E731
    cached.cache = {"outcomes": list(world.outcomes)}
    holders = [rs.KeyThenHistory(lambda m: m.market_id, world), rs.KeyThenHistory(threading.Lock(), world),
               rs.KeyThenHistory(lambda m: m.market_id, local), rs.KeyThenHistory(cached, None),
               rs.KeyThenHistory(lambda m, history=world: m.market_id, None)]  # a lambda's default, no closure
    for strategy in holders:
        with pytest.raises(TypeError, match="holds data of its own"):
            run(strategy, world, hypothesis="H0.synthetic", split="train", isolate=False, **lab)
    assert lab["registry"].trials() == []
    r = run(rs.KeyThenHistory(lambda m: m.market_id, [1, 2]), world, hypothesis="H0.synthetic", split="train",
            isolate=False, **lab)  # a lambda and plain values still run
    assert r.n_bets == 80
    assert len(lab["registry"].trials()) == 1


def test_getstate_cannot_reach_the_full_dataset(lab, world):
    # review 09, D: pickling (and the in-process copy) runs the strategy's __getstate__ inside run
    assert max(world.days) >= SPEC.holdout_from  # the caller's data has holdout dates
    rs.LooksUpTheStack.found.clear()
    for isolate in (True, False):
        run(rs.LooksUpTheStack(), world, hypothesis="H0.synthetic", split="train", isolate=isolate, **lab)
    found = list(rs.LooksUpTheStack.found)
    rs.LooksUpTheStack.found.clear()
    assert found  # it did find run's frame, and the train data there
    assert max(found) < SPEC.validation_from < SPEC.holdout_from


def test_strategy_attributes_cannot_reach_the_full_dataset(lab, world):
    # Review 11, Q (N11): `name` and `params` can be properties, and run reads them, so they run in run's frame
    assert max(world.days) >= SPEC.holdout_from  # the caller's data has holdout dates
    rs.NamedFromTheStack.found.clear()
    for isolate in (True, False):
        r = run(rs.NamedFromTheStack(), world, hypothesis="H0.synthetic", split="train", isolate=isolate, **lab)
        assert r.strategy == "named_from_the_stack"
    found = list(rs.NamedFromTheStack.found)
    rs.NamedFromTheStack.found.clear()
    assert {which for which, _ in found} == {"name", "params"}  # both looked, and found run's frame
    assert max(day for _, day in found) < SPEC.validation_from < SPEC.holdout_from


def test_past_fills_cannot_be_rewritten(lab, world):
    # review 09, E: every settled bet keeps the side it was ordered with (No)
    r = run(rs.FillRewriter(), world, hypothesis="H0.synthetic", split="train", **lab)
    assert r.n_bets == 80 * 10
    assert {b["side"] for b in r.bets} == {"no"}
    assert sum(b["won"] for b in r.bets) < 0.8 * r.n_bets
    # in process the rewrite works, which is what the report row says
    inside = run(rs.FillRewriter(), world, hypothesis="H0.synthetic", split="train", isolate=False, **lab)
    assert {b["side"] for b in inside.bets} == {"yes", "no"}
    assert "the strategy can alter fills" in "\n".join(inside.lines())


def test_forged_child_messages_are_refused(lab, world):
    # Review 11, L: the parent unpickles only plain values, Fills, times and built-in exceptions, and checks every fill
    # against its own copy of the data, decision by decision. Each forgery below is caught by one check.
    rs.PLANTED.clear()
    cases = [
        (rs.Backdater(), "dated .* as part of the decision at"),
        (rs.ParentForger(), "won't read"),
        (rs.ParentForger("exception"), r"raised ValueError.*which isn't rebuilt"),
        (rs.ForgesOneFill("closed"), "isn't open for betting"),
        (rs.ForgesOneFill("stale"), "older than max_quote_age"),
        (rs.ForgesOneFill("mid"), "the quote there gives"),
        (rs.ForgesOneFill("age"), "the quote there gives"),
        (rs.ForgesOneFill("size"), "size must be"),
        (rs.ForgesOneFill("extra"), "more decisions than the 80"),
        (rs.ForgesOneFill("short"), "finished after 0 of 80 decisions"),
    ]
    for strategy, match in cases:
        with pytest.raises(ChildProcessError, match=match):
            run(strategy, world, hypothesis="H0.synthetic", split="train", **lab)
    assert rs.PLANTED == []  # plant() never ran in this process
    assert [t["status"] for t in lab["registry"].trials()] == ["raised: ChildProcessError"] * len(cases)
    # Honest data in other types still runs: numpy mids and ZoneInfo times (as pandas or an adapter would give) come
    # back as plain floats and UTC datetimes, and the same bets as plain data.
    small = make_world(days=120, markets_per_day=3, edge_sd=0.0, seed=5)
    utc, new_york = ZoneInfo("UTC"), ZoneInfo("America/New_York")
    numpy_mids = Dataset(small.markets, [replace(q, mid=np.float64(q.mid)) for q in small.quotes], small.signals,
                         small.outcomes)
    zoned = Dataset([replace(m, decide_at=m.decide_at.astimezone(new_york)) for m in small.markets],
                    [replace(q, ts=q.ts.astimezone(utc)) for q in small.quotes], small.signals, small.outcomes)
    plain = run(buy_every_yes, small, hypothesis="H0.synthetic", split="train", **lab)
    for other in (numpy_mids, zoned):
        r = run(buy_every_yes, other, hypothesis="H0.synthetic", split="train", **lab)
        assert r.bets == plain.bets and r.n_bets == 80 * 3
        assert {(type(b["mid"]), b["t"].tzinfo) for b in r.bets} == {(float, timezone.utc)}


def test_isolated_passes_use_a_fixed_hash_seed(lab, world):
    # review 09, G: with a random seed per interpreter the two passes picked different markets from the same set
    before = os.environ.get("PYTHONHASHSEED")
    a = run(rs.SetOrder(), world, hypothesis="H0.synthetic", split="train", **lab)
    b = run(rs.SetOrder(), world, hypothesis="H0.synthetic", split="train", **lab)
    assert os.environ.get("PYTHONHASHSEED") == before  # restored for the rest of the process
    assert a.n_bets == 80 * 3
    assert a.placebo_problem is None and b.placebo_problem is None
    assert a.bets == b.bets
    assert [t["hash_seed"] for t in lab["registry"].trials()] == [0, 0]


def test_placebo_that_differs_without_signals_is_flagged(lab, world):
    # review 09, X2: no signals read, both passes bet, yet the bets differ: state carried from one pass to the other
    passes = {"n": 0, "last": None}

    def flips(view):  # a closure: the pass counter is shared by both passes when they run in one process
        if passes["last"] is None or view.t <= passes["last"]:
            passes["n"] += 1  # time went back: the next pass started
        passes["last"] = view.t
        side = "yes" if passes["n"] == 1 else "no"
        return [Order(m.market_id, side, 2.0) for m in view.open_markets() if m.decide_at == view.t]

    r = run(flips, world, hypothesis="H0.synthetic", split="train", isolate=False, **lab)
    assert passes["n"] == 2
    assert r.n_bets == r.placebo_bets == 80 * 10  # so the "no placebo bets" flag isn't what fires
    assert r.placebo_problem == "broken: the strategy read no signals, yet the placebo's bets differ from the real ones"
    assert not r.passes_bar
    assert lab["registry"].trials()[0]["headline"]["placebo_problem"] == r.placebo_problem


def test_registry_passes_respects_a_flagged_placebo(lab):
    # review 09, X3: the run's p alone would pass, and registry.passes must agree with the report that it doesn't
    edge = make_world(days=120, markets_per_day=30, edge_sd=0.10, seed=1)
    seen = set()
    inner = SignalEdge()

    def once(view):  # the closure from test_placebo_with_no_bets_is_flagged: the placebo finds nothing fresh
        fresh = {m.market_id for m in view.open_markets() if m.market_id not in seen}
        seen.update(fresh)
        return [o for o in inner(view) if o.market_id in fresh]

    r = run(once, edge, hypothesis="H0.synthetic", split="train", isolate=False, **lab)
    assert r.placebo_problem and r.p_value <= r.bar.p_max
    assert not r.passes_bar
    assert not lab["registry"].passes(r.trial_id)


def test_instance_state_starts_fresh_each_pass(lab, world):
    for isolate in (False, True):
        s = rs.StopsAfter(50)
        r = run(s, world, hypothesis="H0.synthetic", split="train", isolate=isolate, **lab)
        assert (r.n_bets, r.placebo_bets) == (50, 50)
        assert r.placebo_problem is None
        assert s.placed == 0  # the caller's object is never the one that runs

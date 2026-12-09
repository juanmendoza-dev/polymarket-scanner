import json
import math
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest

from conftest import load_fixture
from pmscan.weather import diagnostics as dg
from pmscan.weather.rule import cost_per_share
from pmscan.weather.backtest import brier_rows
from pmscan.weather.summary import brier, write_summary
from test_backtest import run_all, world  # noqa: F401  (pytest fixture)


def test_band_of():
    assert [dg.band_of(m) for m in (0.04, 0.05, 0.099, 0.10, 0.2, 0.5, 0.95, 0.96)] == [
        None, "5-10c", "5-10c", "10-20c", "20-50c", "50-95c", "50-95c", None]


def test_profit_curve_falls_as_cost_rises(world):
    _, _, scored, bets, _ = world
    curve = dg.profit_curve(scored)
    assert [r["added"] for r in curve] == list(dg.CURVE_COSTS)
    assert curve[2]["bets"] == len(bets)  # the 2c point is the verdict's own bets
    counts = [r["bets"] for r in curve]
    ppb = [r["profit_per_bet"] for r in curve if r["profit_per_bet"] is not None]
    assert counts == sorted(counts, reverse=True)
    assert ppb == sorted(ppb, reverse=True)


def test_break_even_interpolates_the_crossing():
    curve = [{"added": 0.0, "profit_per_bet": 0.30}, {"added": 0.01, "profit_per_bet": 0.10},
             {"added": 0.02, "profit_per_bet": -0.10}, {"added": 0.03, "profit_per_bet": -0.20}]
    assert dg.break_even(curve) == pytest.approx(0.015)
    assert dg.break_even([{"added": 0.0, "profit_per_bet": -0.1}, {"added": 0.01, "profit_per_bet": -0.2}]) is None
    assert dg.break_even([{"added": 0.0, "profit_per_bet": 0.1}, {"added": 0.01, "profit_per_bet": None}]) is None


def _bet(mid, won, profit):
    return {"mid": mid, "won": won, "profit": profit, "target": date(2026, 6, 1)}


def test_mid_bands_and_cheap_bound():
    bets = [_bet(0.06, True, 20.0), _bet(0.08, False, -2.0), _bet(0.30, False, -2.0), _bet(0.70, True, 0.8)]
    bands = {r["band"]: r for r in dg.by_mid_band(bets)}
    assert bands["5-10c"]["bets"] == 2 and bands["5-10c"]["profit_per_bet"] == pytest.approx(9.0)
    assert bands["10-20c"]["bets"] == 0 and bands["10-20c"]["profit_per_bet"] is None
    cb = dg.cheap_bound(bets)
    assert cb["bets"] == 2 and cb["profit_per_bet"] == pytest.approx(9.0)
    win = 2.0 / cost_per_share(0.12, 0.0) - 2.0
    assert cb["bound_profit_per_bet"] == pytest.approx((win - 2.0) / 2)


def test_spread_by_band_from_saved_books(tmp_path):
    books = load_fixture("books_weather.json")
    empty_bids = load_fixture("book_empty_bids.json")
    path = tmp_path / "books.jsonl"
    path.write_text(json.dumps(books) + "\n" + json.dumps([empty_bids]) + "\n", encoding="utf-8")
    rows = {r["band"]: r for r in dg.spread_by_band([path])}

    want = []
    for b in books + [empty_bids]:
        q = dg._book_quote(b)
        if q and dg.band_of(q[0]):
            want.append((dg.band_of(q[0]), q))
    assert sum(r["books"] for r in rows.values()) == len(want)
    # the no-bid book: bid counts as 0, so mid = ask / 2 and ask - mid = ask / 2
    ask = min(float(a["price"]) for a in empty_bids["asks"])
    assert dg._book_quote(empty_bids) == (pytest.approx(ask / 2), pytest.approx(ask / 2), True)
    assert rows["20-50c"]["books"] == 3 and rows["20-50c"]["no_bid_share"] == pytest.approx(1 / 3)
    assert rows["10-20c"]["median"] == pytest.approx(0.005)


def test_spread_by_band_reads_scanner_weather_rows(tmp_path):
    df = pd.DataFrame({"category": ["weather-daily-temp", "weather-daily-temp", "sports"],
                       "best_bid": [0.10, math.nan, 0.40], "best_ask": [0.14, 0.12, 0.42]})
    p = tmp_path / "markets.parquet"
    df.to_parquet(p, index=False)
    rows = {r["band"]: r for r in dg.spread_by_band([], [p])}
    assert rows["10-20c"]["books"] == 1 and rows["10-20c"]["median"] == pytest.approx(0.02)
    assert rows["5-10c"]["books"] == 1 and rows["5-10c"]["no_bid_share"] == 1.0
    assert rows["20-50c"]["books"] == 0


def test_cost_lines_without_books_say_so(world):
    _, _, scored, bets, _ = world
    text = "\n".join(dg.cost_lines(scored, bets, dg.spread_by_band([])))
    assert "no saved books found" in text
    assert "| 2c |" in text and "| 10c |" in text


def test_diagnostics_leave_the_verdict_alone(tmp_path, world):
    _, _, scored, bets, _ = world
    args = (bets, bets[:5], [{"target": b["target"], "series": b["series"], "prob": 0.5, "market": 0.5, "won": True}
                             for b in bets], [("city-days", 90)], {"generated": "x"})
    plain = write_summary(tmp_path / "a", *args).read_text(encoding="utf-8")
    with_diag = write_summary(tmp_path / "b", *args, diagnostics=dg.cost_lines(scored, bets, None)).read_text(encoding="utf-8")
    head = plain.split("## Diagnostics")[0]
    assert with_diag.startswith(head.split("Files:")[0])
    assert "## Diagnostics (not part of the verdict)" in with_diag
    assert with_diag.index("## Verdict") < with_diag.index("## Diagnostics")


def _row(target, prob, market, won, slug="a"):
    return {"slug": slug, "target": target, "prob": prob, "market": market, "won": won}


def test_paired_score_range_is_ours_minus_market():
    rows = []
    for d in range(28):
        day = date(2026, 6, 1) + timedelta(days=d)
        p = 0.7 if d % 3 else 0.2  # ours is better on most days, worse on every third
        rows += [_row(day, p, 0.5, True, str(d)), _row(day, 1 - p, 0.5, False, str(d))]
    got = dg.paired_score_range(rows)
    ours, market = brier(rows)
    assert got["brier"][0] == pytest.approx(ours - market)
    logs = [-math.log(0.7 if d % 3 else 0.2) + math.log(0.5) for d in range(28)]
    assert got["log"][0] == pytest.approx(sum(logs) / 28)
    for mean, lo, hi in got.values():
        assert lo < mean < hi
    assert dg.paired_score_range([])["brier"][0] != dg.paired_score_range([])["brier"][0]  # nan


def test_log_score_by_hand():
    rows = [_row(date(2026, 6, 1), 0.5, 0.25, True, "a"), _row(date(2026, 6, 1), 0.5, 0.75, False, "a"),
            _row(date(2026, 6, 2), 0.0, 0.1, True, "b"), _row(date(2026, 6, 2), 1.0, 0.9, False, "b")]
    ours, market = dg.log_score(rows)
    assert ours == pytest.approx((-math.log(0.5) - math.log(1e-6)) / 2)  # a zero probability is clipped at 1e-6
    assert market == pytest.approx((-math.log(0.25) - math.log(0.1)) / 2)


def test_calibration_by_hand():
    rows = [_row(date(2026, 6, 1), p, m, w) for p, m, w in
            [(0.02, 0.5, False), (0.04, 0.5, False), (0.15, 0.12, True), (0.95, 0.95, True), (1.0, 0.99, False)]]
    ours = {r["bin"]: r for r in dg.calibration(rows, "prob")}
    assert ours["0%-5%"] == {"bin": "0%-5%", "n": 2, "predicted": pytest.approx(0.03), "observed": 0.0}
    assert ours["10%-20%"]["n"] == 1 and ours["10%-20%"]["observed"] == 1.0
    assert ours["90%-100%"] == {"bin": "90%-100%", "n": 2, "predicted": pytest.approx(0.975), "observed": 0.5}
    assert ours["50%-60%"]["n"] == 0 and ours["50%-60%"]["predicted"] is None
    market = {r["bin"]: r for r in dg.calibration(rows, "market")}
    assert market["50%-60%"]["n"] == 2
    assert sum(r["n"] for r in market.values()) == len(rows)


def test_score_lines_render(world):
    from pmscan.weather.backtest import brier_rows

    _, _, scored, _, _ = world
    text = "\n".join(dg.score_lines(brier_rows(scored)))
    assert "### Accuracy" in text and "| 90%-100% |" in text and "Brier (per bucket)" in text


def test_winner_z_and_fit_lines(world):
    from dataclasses import replace

    from pmscan.weather.backtest import brier_rows

    _, _, scored, bets, _ = world
    s = scored[0]
    lo, hi = next((b.lo, b.hi) for b in s.day.cd.buckets if b.won)
    assert dg.winner_z(s) == pytest.approx(((lo + hi) / 2 - s.day.high_c - s.bias) / s.sigma)
    # a far-off day: the top bucket ("31°C or higher") won, so z uses its finite edge 30.5
    top = len(s.day.cd.buckets) - 1
    far_cd = replace(s.day.cd, buckets=tuple(replace(b, won=i == top) for i, b in enumerate(s.day.cd.buckets)))
    far = replace(s, day=replace(s.day, cd=far_cd), at_bound=True)
    assert dg.winner_z(far) == pytest.approx((30.5 - s.day.high_c - s.bias) / s.sigma)
    assert dg.winner_z(far) > 4
    text = "\n".join(dg.fit_lines([far, *scored[1:]], bets, brier_rows(scored)))
    assert "1 ended on a bound" in text and far_cd.slug in text
    assert "| 30-59 |" in text
    assert [dg.n_past_band(n) for n in (29, 30, 59, 60, 119, 120, 400)] == ["<30", "30-59", "30-59", "60-119",
                                                                          "60-119", "120+", "120+"]


def _fair_world(tmp_path):
    """Market mids are the true distribution (forecast + 1, sigma 1), so there is no edge to find. Forecasts
    vary only 18-20 °C across dates, so a shuffled forecast is still close: the placebo's fit stays confident
    (small sigma) but wrong, and it does place bets."""
    import random

    from pmscan.rawio import write_json_atomic
    from pmscan.weather.backtest import assemble
    from pmscan.weather.events import CityDay
    from pmscan.weather.forecasts import candidate_runs, entry_time, run_path
    from test_backtest import STATIONS, _buckets, _day_end, _hourly, _market, write_prices

    cache = tmp_path / "cache"
    days = []
    for series, code, seed in (("s", "KAAA", 5), ("t", "EGGG", 6)):
        rng = random.Random(seed)
        tz = STATIONS[code].tz
        for k in range(70):
            target = date(2026, 6, 1) + timedelta(days=k)
            entry = entry_time(target, tz)
            f = round(rng.uniform(18, 20), 1)
            truth = f + 1.0 + rng.gauss(0, 1.0)
            cd = CityDay(series, f"{series}-{target}", target, code, _buckets(series, target, math.floor(truth + 0.5)),
                         _day_end(target, tz) + timedelta(hours=8), 0.01)
            run = candidate_runs(entry)[0]
            write_json_atomic(run_path(cache, code, run), _hourly(run, f))
            write_prices(cache, cd, entry, _market(f + 1.0, 1.0, cd.buckets))
            days.append(cd)
    return assemble(days, STATIONS, cache)[0]


def test_placebo_shuffles_highs_within_each_city_and_nothing_else(tmp_path):
    days = _fair_world(tmp_path)
    shuffled = dg.placebo_days(days)
    assert shuffled == dg.placebo_days(days)  # seeded
    assert [d.cd for d in shuffled] == [d.cd for d in days]
    assert [d.mids for d in shuffled] == [d.mids for d in days]
    for series in ("s", "t"):
        a = sorted(d.high_c for d in days if d.cd.series == series)
        b = sorted(d.high_c for d in shuffled if d.cd.series == series)
        assert a == b
    assert sum(x.high_c != y.high_c for x, y in zip(days, shuffled)) > 100


def test_placebo_loses_against_fair_prices(tmp_path):
    from pmscan.weather.backtest import score_days

    days = _fair_world(tmp_path)
    real_rows = brier_rows(score_days(days)[0])
    p = dg.placebo(days)
    assert p["bets"] > 20
    assert p["profit_per_bet"] < 0
    assert p["brier"] > brier(real_rows)[0]
    assert p["log"] > dg.log_score(real_rows)[0]
    assert "### Placebo" in "\n".join(dg.placebo_lines(days))


def test_breakdown_keys_on_bets_and_rows(tmp_path):
    from pmscan.weather.backtest import assemble, place_bets, score_days
    from test_golden import STATIONS as GOLDEN_STATIONS
    from test_golden import world_b

    cache = tmp_path / "b"
    scored, _ = score_days(assemble(world_b(cache), GOLDEN_STATIONS, cache)[0])
    bets, rows = place_bets(scored, 0.02), brier_rows(scored)
    f_bets = [b for b in bets if b["series"] == "f"]
    assert {b["unit"] for b in f_bets} == {"F"} and {b["unit"] for b in bets if b["series"] == "j"} == {"C"}
    assert {b["run_used"] for b in f_bets} == {"primary", "-6h"}  # every 7th °F day falls back
    for b in bets:
        behind = (b["entry"] - b["run"]).total_seconds() / 3600
        assert (b["run_used"] == "primary") == (behind < 14)
    assert {b["source"] for b in bets} == {"unknown"}  # synthetic CityDays don't say how they resolve
    assert {b["cycle"] for b in bets} == {"from 2026-05-12 06Z"}  # every scored day here is after the change
    text = "\n".join(dg.breakdown_lines(bets, rows))
    for heading in ("Forecast run used", "Unit", "Resolution source", "ECMWF model cycle"):
        assert heading in text
    assert "| -6h |" in text and "| F |" in text


def test_cycle_tag_switches_at_the_2026_05_12_06z_run(world):
    from dataclasses import replace

    from pmscan.weather.backtest import tags

    d = world[2][0].day
    before = replace(d, run=datetime(2026, 5, 12, 0, tzinfo=timezone.utc), entry=datetime(2026, 5, 12, 8, tzinfo=timezone.utc))
    after = replace(d, run=datetime(2026, 5, 12, 6, tzinfo=timezone.utc), entry=datetime(2026, 5, 12, 14, tzinfo=timezone.utc))
    assert tags(before)["cycle"] == "before 2026-05-12 06Z" and tags(before)["run_used"] == "primary"
    assert tags(after)["cycle"] == "from 2026-05-12 06Z"
    assert tags(replace(after, run=datetime(2026, 5, 11, 18, tzinfo=timezone.utc)))["run_used"] == "-12h"

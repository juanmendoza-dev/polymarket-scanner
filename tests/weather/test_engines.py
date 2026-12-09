from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

import pytest

from pmscan.weather.backtest import assemble, common_days, place_bets, score_days
from pmscan.weather.engines import (
    EcmwfLag24,
    EcmwfOpenMeteo,
    EngineForecast,
    LookaheadError,
    engine_dir,
    engine_high,
)
from pmscan.weather.forecasts import candidate_runs, entry_time, load_forecast
from pmscan.weather.stations import Station
from test_backtest import STATIONS, build

UTC = timezone.utc


@dataclass
class FakeEngine:
    """Serves whatever hourly series `make(station, entry)` returns, available `delay` after its run."""

    make: object
    delay: timedelta = timedelta(hours=8)
    name: str = "fake"
    asked: list = field(default_factory=list)

    def forecast(self, station, entry):
        self.asked.append((station.code, entry))
        got = self.make(station, entry)
        if got is None:
            return None
        run, hourly = got
        return EngineForecast(run, run + self.delay, hourly)

    def status(self, station, entry):
        return "not downloaded"


def test_default_engine_is_the_rules_ecmwf_run(tmp_path):
    cache = tmp_path / "cache"
    days = build(cache, ["KAAA"] * 3)
    engine = EcmwfOpenMeteo(cache)
    assert engine.name == "ecmwf_ifs025"
    entry = entry_time(days[1].target, "America/Chicago")
    fc = engine.forecast(STATIONS["KAAA"], entry)
    run, hourly = load_forecast(cache, "KAAA", entry)
    assert (fc.run, fc.hourly) == (run, hourly)
    assert fc.available_at == run + timedelta(hours=8) <= entry
    assert engine_dir(cache, "graphcast") == cache / "engines" / "graphcast"


def test_assemble_defaults_to_the_ecmwf_engine(tmp_path):
    cache = tmp_path / "cache"
    days = build(cache, ["KAAA"] * 5)
    default, _ = assemble(days, STATIONS, cache)
    explicit, _ = assemble(days, STATIONS, cache, engine=EcmwfOpenMeteo(cache))
    assert default == explicit
    assert {d.engine for d in default} == {"ecmwf_ifs025"}


def test_engine_whose_forecast_came_after_entry_is_refused(tmp_path):
    cache = tmp_path / "cache"
    days = build(cache, ["KAAA"] * 3)

    def late(station, entry):  # a run that would only be out 1 minute after entry
        run = entry - timedelta(hours=8)
        return run, {"time": [], "temperature_2m": []}

    engine = FakeEngine(late, delay=timedelta(hours=8, minutes=1))
    with pytest.raises(LookaheadError, match="after entry"):
        assemble(days, STATIONS, cache, engine=engine)
    on_time = FakeEngine(late, delay=timedelta(hours=8))
    _, skips = assemble(days, STATIONS, cache, engine=on_time)  # exactly at entry is fine
    assert skips["forecast incomplete"] == 3


def test_every_engine_gets_the_same_local_day_window():
    """Chicago 2026-11-01 has 25 local hours (05:00Z to 06:00Z next day). An engine can't use its own window."""
    st = Station("KAAA", 40.0, -90.0, "America/Chicago")
    target = date(2026, 11, 1)
    entry = entry_time(target, st.tz)
    start = datetime(2026, 10, 31, tzinfo=UTC)
    values = [float(i) for i in range(96)]

    def rising(station, e):
        return start, {"time": [(start + timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M") for h in range(96)],
                       "temperature_2m": values}

    fc, high = engine_high(FakeEngine(rising, delay=timedelta(0)), st, target, entry)
    assert high == 53.0  # 05:00Z Nov 2 is the last hour of the local day; the UTC day would end at 47


def test_engine_none_is_counted_by_its_status(tmp_path):
    cache = tmp_path / "cache"
    days = build(cache, ["KAAA"] * 4)
    engine = FakeEngine(lambda st, e: None)
    assembled, skips = assemble(days, STATIONS, cache, engine=engine)
    assert assembled == [] and skips["forecast not downloaded"] == 4


def test_bets_record_the_engine(tmp_path):
    cache = tmp_path / "cache"
    days = build(cache, ["KAAA"] * 40)

    def same_as_ecmwf(station, entry):
        return load_forecast(cache, station.code, entry)

    scored, _ = score_days(assemble(days, STATIONS, cache, engine=FakeEngine(same_as_ecmwf))[0])
    bets = place_bets(scored, 0.02)
    assert bets and {b["engine"] for b in bets} == {"fake"}


def _ecmwf_copy(cache, name, drop=()):
    """An engine serving the same runs as the default one, minus the targets in `drop`."""

    def make(station, entry):
        local_target = entry_time_target(entry, station.tz)
        return None if local_target in drop else load_forecast(cache, station.code, entry)

    return FakeEngine(make, name=name)


def entry_time_target(entry, tz):
    from zoneinfo import ZoneInfo

    return entry.astimezone(ZoneInfo(tz)).date() + timedelta(days=1)


def test_engines_are_scored_on_the_same_city_days(tmp_path):
    cache = tmp_path / "cache"
    days = build(cache, ["KAAA"] * 45)
    missing = {days[k].target for k in (3, 20, 40)}
    a = assemble(days, STATIONS, cache, engine=_ecmwf_copy(cache, "a"))[0]
    b = assemble(days, STATIONS, cache, engine=_ecmwf_copy(cache, "b", drop=missing))[0]
    assert len(a) == 45 and len(b) == 42
    same = common_days({"a": a, "b": b})
    assert [d.cd.slug for d in same["a"]] == [d.cd.slug for d in same["b"]]
    (sa, skips_a), (sb, skips_b) = score_days(same["a"]), score_days(same["b"])
    assert [(s.day.cd.slug, s.n_past) for s in sa] == [(s.day.cd.slug, s.n_past) for s in sb]
    assert skips_a == skips_b
    # without common_days, engine a would leave warm-up earlier and fit on more days
    assert [s.n_past for s in score_days(a)[0]][-1] > [s.n_past for s in sa][-1]


def test_identical_forecasts_give_identical_bets(tmp_path):
    cache = tmp_path / "cache"
    days = build(cache, ["KAAA"] * 40)
    same = common_days({n: assemble(days, STATIONS, cache, engine=_ecmwf_copy(cache, n))[0] for n in ("a", "b")})
    bets = {n: [{k: v for k, v in b.items() if k != "engine"} for b in place_bets(score_days(d)[0], 0.02)]
            for n, d in same.items()}
    assert bets["a"] and bets["a"] == bets["b"]


def test_prices_costs_and_verdict_take_no_engine():
    import inspect

    from pmscan.weather import backtest, prices, rule, summary

    shared = [backtest.score_days, backtest.place_bets, backtest.brier_rows, prices.load_prices,
              prices.load_price_points, rule.cost_per_share, rule.choose, rule.settle, rule.sum_ok,
              summary.verdict, summary.headline, summary.bootstrap_range]
    for fn in shared:
        assert "engine" not in inspect.signature(fn).parameters, fn.__name__


def test_lag24_uses_the_previous_days_run(tmp_path):
    cache = tmp_path / "cache"
    days = build(cache, ["KAAA"] * 40)
    lag = EcmwfLag24(cache)
    st = STATIONS["KAAA"]
    for prev, cd in zip(days, days[1:]):
        entry = entry_time(cd.target, st.tz)
        fc = lag.forecast(st, entry)
        allowed_prev = candidate_runs(entry_time(prev.target, st.tz))[0]
        assert fc.run == allowed_prev  # never newer than the day before's allowed run
        assert fc.run <= candidate_runs(entry)[0] - timedelta(hours=18)
        assert fc.available_at <= entry_time(prev.target, st.tz) < entry
    assembled, skips = assemble(days, STATIONS, cache, engine=lag)
    assert skips == {"forecast not downloaded": 1}  # the first day has no day before it
    by_slug = {d.cd.slug: d for d in assembled}
    ecmwf = {d.cd.slug: d for d in assemble(days, STATIONS, cache)[0]}
    for prev, cd in zip(days, days[1:]):
        assert by_slug[cd.slug].high_c == ecmwf[prev.slug].high_c  # build() caches a flat forecast per day
        assert by_slug[cd.slug].engine == "ecmwf_ifs025_lag24"


def test_lag24_skips_days_its_run_doesnt_cover(tmp_path):
    from pmscan.rawio import write_json_atomic
    from pmscan.weather.forecasts import run_path

    cache = tmp_path / "cache"
    days = build(cache, ["KAAA"] * 3)
    st = STATIONS["KAAA"]
    run = candidate_runs(entry_time(days[0].target, st.tz))[0]
    short = {"time": [(run + timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M") for h in range(40)],
             "temperature_2m": [20.0] * 40}  # ends before day 1's local day does
    write_json_atomic(run_path(cache, "KAAA", run), short)
    _, skips = assemble(days[1:2], STATIONS, cache, engine=EcmwfLag24(cache))
    assert skips == {"forecast incomplete": 1}


def test_lag_lines_compare_on_the_common_days(tmp_path):
    from pmscan.weather import diagnostics as dg

    cache = tmp_path / "cache"
    days = build(cache, ["KAAA"] * 45) + build(cache, ["EGGG"] * 45, series="t", seed=1)
    same = common_days({"ecmwf_ifs025": assemble(days, STATIONS, cache)[0],
                        "ecmwf_ifs025_lag24": assemble(days, STATIONS, cache, engine=EcmwfLag24(cache))[0]})
    assert len(same["ecmwf_ifs025"]) == len(same["ecmwf_ifs025_lag24"]) == 88
    text = "\n".join(dg.lag_lines(same, "ecmwf_ifs025", "ecmwf_ifs025_lag24"))
    assert "### Same rule with a run ~24h older" in text and "same 88 city-days" in text
    assert "| ecmwf_ifs025_lag24 |" in text
    m, lo, hi = dg.paired_log_range(*(dg.engine_rows(same[n])[1] for n in ("ecmwf_ifs025", "ecmwf_ifs025_lag24")))
    assert m > 0 and lo < m < hi  # in build()'s world yesterday's forecast says nothing about today

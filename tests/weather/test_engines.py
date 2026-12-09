from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

import pytest

from pmscan.weather.backtest import assemble, place_bets, score_days
from pmscan.weather.engines import EcmwfOpenMeteo, EngineForecast, LookaheadError, engine_dir, engine_high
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

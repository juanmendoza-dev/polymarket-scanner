"""Backtest assembly on synthetic caches. The leak tests change everything an 18:00 trader could not have
known and check that the bet doesn't move; the positive controls check the test can see a change at all."""

import math
import random
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from scipy.special import ndtr

from pmscan.rawio import read_json, write_json_atomic
from pmscan.weather.backtest import assemble, brier_rows, place_bets, score_days
from pmscan.weather.events import Bucket, CityDay
from pmscan.weather.forecasts import candidate_runs, entry_time, forecast_status, load_forecast, run_path
from pmscan.weather.stations import Station

UTC = timezone.utc
STATIONS = {
    "KAAA": Station("KAAA", 40.0, -90.0, "America/Chicago"),
    "KBBB": Station("KBBB", 41.0, -91.0, "America/Chicago"),
    "EGGG": Station("EGGG", 51.0, 0.0, "Europe/London"),
}
EDGES = list(range(10, 31))  # buckets "9°C or below", "10°C" .. "30°C", "31°C or higher"


def _buckets(series, target, winner_value):
    out = [Bucket("9°C or below", -math.inf, 9.5, "C", f"{series}{target}-lo", None)]
    out += [Bucket(f"{v}°C", v - 0.5, v + 0.5, "C", f"{series}{target}-{v}", None) for v in EDGES]
    out += [Bucket("31°C or higher", 30.5, math.inf, "C", f"{series}{target}-hi", None)]
    return tuple(replace(b, won=b.lo <= winner_value < b.hi) for b in out)


def _day_end(target, tz):
    return datetime.combine(target + timedelta(days=1), time(0), tzinfo=ZoneInfo(tz)).astimezone(UTC)


def _hourly(run, value):
    return {
        "time": [(run + timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M") for h in range(96)],
        "temperature_2m": [value] * 96,
    }


def _market(mu, sigma, buckets):
    return [float(ndtr((b.hi - mu) / sigma) - ndtr((b.lo - mu) / sigma)) for b in buckets]


def _rotate(xs, k):
    return xs[k:] + xs[:k]


def write_prices(cache, cd, entry, mids, after_shift=5):
    """A point 30 min before entry (the real mid) and one 30 min after: the same mids moved `after_shift`
    buckets over, so a leak would still pass the sum check but change prices."""
    ts = int(entry.timestamp())
    after = _rotate(list(mids), after_shift)
    history = {b.yes_token: [{"t": ts - 1800, "p": m}, {"t": ts + 1800, "p": a}] for b, m, a in zip(cd.buckets, mids, after)}
    write_json_atomic(cache / "prices" / cd.series / f"{cd.target}.json", {"entry_ts": ts, "history": history})


def build(cache, stations_by_day, series="s", start=date(2026, 6, 1), seed=0):
    """One city-day per entry in stations_by_day. True high = forecast + 1.0 + N(0, 1). Market mids are a
    wide normal around the forecast, so the model finds edges. A later run with a +10 °C forecast is
    also cached for every day."""
    rng = random.Random(seed)
    days = []
    for k, code in enumerate(stations_by_day):
        st = STATIONS[code]
        target = start + timedelta(days=k)
        entry = entry_time(target, st.tz)
        f = round(rng.uniform(14, 24), 1)
        truth = f + 1.0 + rng.gauss(0, 1.0)
        cd = CityDay(series, f"{series}-{target}", target, code, _buckets(series, target, math.floor(truth + 0.5)),
                     _day_end(target, st.tz) + timedelta(hours=8), 0.01)
        run = candidate_runs(entry)[0]
        write_json_atomic(run_path(cache, code, run), _hourly(run, f))
        write_json_atomic(run_path(cache, code, run + timedelta(hours=6)), _hourly(run + timedelta(hours=6), f + 10))
        write_prices(cache, cd, entry, _market(f + 1.0, 3.0, cd.buckets))
        days.append(cd)
    return days


def run_all(cache, city_days):
    assembled, _ = assemble(city_days, STATIONS, cache)
    scored, _ = score_days(assembled)
    return scored, place_bets(scored, 0.02)


def _bet_on(bets, slug):
    return next(b for b in bets if b["slug"] == slug)


@pytest.fixture
def world(tmp_path):
    cache = tmp_path / "cache"
    city_days = build(cache, ["KAAA"] * 45) + build(cache, ["EGGG"] * 45, series="t", seed=1)
    scored, bets = run_all(cache, city_days)
    assert len(bets) > 10
    x = next(b for b in reversed(bets) if b["series"] == "s")
    return cache, city_days, scored, bets, x


def _probs_of(scored, slug):
    return next(s.probs for s in scored if s.day.cd.slug == slug)


def test_future_mutation_changes_nothing(world):
    cache, city_days, scored, bets, x = world
    x_entry = x["entry"]

    # 1. every run that started less than 8h before its entry gets wild new temperatures
    for cd in city_days:
        st = STATIONS[cd.station]
        later = candidate_runs(entry_time(cd.target, st.tz))[0] + timedelta(hours=6)
        write_json_atomic(run_path(cache, cd.station, later), _hourly(later, -40.0))
    # 2. every price point after entry changes
    for cd in city_days:
        entry = entry_time(cd.target, STATIONS[cd.station].tz)
        mids = [h[0]["p"] for h in read_json(cache / "prices" / cd.series / f"{cd.target}.json")["history"].values()]
        write_prices(cache, cd, entry, mids, after_shift=-5)
    # 3. every day resolved at or after X's entry gets a different winner
    flipped = [
        replace(cd, buckets=_buckets(cd.series, cd.target, 30.0)) if cd.resolved_at >= x_entry else cd
        for cd in city_days
    ]

    scored2, bets2 = run_all(cache, flipped)
    assert _bet_on(bets2, x["slug"]) == x
    assert _probs_of(scored2, x["slug"]) == _probs_of(scored, x["slug"])


def test_changing_the_run_used_changes_the_result(world):
    """Positive control for the leak test: the mutation machinery can move X's numbers."""
    cache, city_days, scored, _, x = world
    run = x["run"]
    write_json_atomic(run_path(cache, x["station"], run), _hourly(run, x["high_c"] + 3.0))
    scored2, _ = run_all(cache, city_days)
    assert _probs_of(scored2, x["slug"]) != _probs_of(scored, x["slug"])


def test_changing_a_past_outcome_changes_the_result(world):
    cache, city_days, scored, _, x = world
    past = [cd for cd in city_days if cd.series == "s" and cd.resolved_at < x["entry"]]
    flipped = [replace(cd, buckets=_buckets(cd.series, cd.target, 30.0)) if cd in past[:10] else cd for cd in city_days]
    scored2, _ = run_all(cache, flipped)
    assert _probs_of(scored2, x["slug"]) != _probs_of(scored, x["slug"])


def test_warm_up_needs_30_resolved_days(tmp_path):
    cache = tmp_path / "cache"
    assembled, _ = assemble(build(cache, ["KAAA"] * 40), STATIONS, cache)
    scored, skips = score_days(assembled)
    # day k has k-1 days resolved before its entry (day k-1 resolves the morning after its own target)
    assert skips["warm-up"] == 31
    assert len(scored) == 9
    assert min(s.n_past for s in scored) == 30


def test_station_change_restarts_warm_up(tmp_path):
    cache = tmp_path / "cache"
    assembled, _ = assemble(build(cache, ["KAAA"] * 40 + ["KBBB"] * 35), STATIONS, cache)
    scored, skips = score_days(assembled)
    assert skips["warm-up"] == 31 + 31
    assert {s.day.station.code for s in scored} == {"KAAA", "KBBB"}


def test_assemble_skip_reasons(tmp_path):
    cache = tmp_path / "cache"
    days = build(cache, ["KAAA"] * 5)
    no_station = replace(days[0], station=None, slug="a")
    unknown = replace(days[0], station="ZZZZ", slug="b")
    early_close = replace(days[1], resolved_at=entry_time(days[1].target, "America/Chicago") - timedelta(hours=1))
    no_fc = replace(days[2], station="KBBB")
    entry = entry_time(days[3].target, "America/Chicago")
    run = candidate_runs(entry)[0]
    fc = _hourly(run, 20.0)
    fc["temperature_2m"][30] = None  # run is 12Z the day before, so hour 30 = 13:00 local on the target day
    write_json_atomic(run_path(cache, "KAAA", run), fc)
    no_run = days[0]  # all three allowed runs cached as unavailable at the source
    for r in candidate_runs(entry_time(no_run.target, "America/Chicago")):
        write_json_atomic(run_path(cache, "KAAA", r), {"unavailable": "not available"})
    days_in = [no_station, unknown, early_close, no_fc, no_run, days[3], days[4]]
    assembled, skips = assemble(days_in, STATIONS, cache)
    assert [d.cd.slug for d in assembled] == [days[4].slug]
    assert skips == {
        "no station": 1,
        "station not found": 1,
        "closed at or before entry": 1,
        "forecast not downloaded": 1,
        "no run at source": 1,
        "forecast incomplete": 1,
    }


def test_forecast_status_agrees_with_load_forecast(tmp_path):
    entry = datetime(2026, 6, 30, 23, tzinfo=UTC)
    first, second, third = candidate_runs(entry)
    cases = {
        "nothing cached": [],
        "first ok": [(first, True)],
        "first missing at source, second ok": [(first, False), (second, True)],
        "first missing at source, second not downloaded": [(first, False)],
        "all missing at source": [(first, False), (second, False), (third, False)],
    }
    want = {
        "nothing cached": "not downloaded",
        "first ok": "ok",
        "first missing at source, second ok": "ok",
        "first missing at source, second not downloaded": "not downloaded",
        "all missing at source": "unavailable at source",
    }
    for name, files in cases.items():
        cache = tmp_path / name
        for run, has_data in files:
            write_json_atomic(run_path(cache, "KAAA", run), _hourly(run, 1.0) if has_data else {"unavailable": "x"})
        status = forecast_status(cache, "KAAA", entry)
        assert status == want[name], name
        assert (load_forecast(cache, "KAAA", entry) is not None) == (status == "ok"), name


def test_day_that_closed_during_its_target_day_is_kept(tmp_path):
    """The old "closed before day ended" filter dropped these, and they are mostly days the top bucket won
    (all buckets settle once the high passes the top edge). A trader at 18:00 the day before couldn't know."""
    cache = tmp_path / "cache"
    days = build(cache, ["KAAA"] * 40)
    k = 35
    closed_at = datetime.combine(days[k].target, time(15), tzinfo=ZoneInfo("America/Chicago")).astimezone(UTC)
    early = replace(days[k], buckets=_buckets("s", days[k].target, 40.0), resolved_at=closed_at)
    days[k] = early
    assembled, skips = assemble(days, STATIONS, cache)
    scored, _ = score_days(assembled)
    by_slug = {s.day.cd.slug: s for s in scored}
    assert early.slug in by_slug  # still a test day
    assert sum(skips.values()) == 0
    # and it is history for the next day, whose entry (18:00 local on the same date) comes after 15:00
    assert by_slug[days[k + 1].slug].n_past == by_slug[early.slug].n_past + 2


def test_day_closed_at_or_before_its_own_entry_is_skipped(tmp_path):
    cache = tmp_path / "cache"
    days = build(cache, ["KAAA"] * 3)
    entry = entry_time(days[1].target, "America/Chicago")
    at_entry = replace(days[1], resolved_at=entry)
    just_after = replace(days[2], resolved_at=entry_time(days[2].target, "America/Chicago") + timedelta(seconds=1))
    assembled, skips = assemble([days[0], at_entry, just_after], STATIONS, cache)
    assert [d.cd.slug for d in assembled] == [days[0].slug, days[2].slug]
    assert skips == {"closed at or before entry": 1}


def test_price_problems_are_skipped(tmp_path):
    cache = tmp_path / "cache"
    days = build(cache, ["KAAA"] * 34)
    entry = entry_time(days[32].target, "America/Chicago")
    write_prices(cache, days[32], entry, [0.5] * len(days[32].buckets))  # sums to 11.5
    (cache / "prices" / "s" / f"{days[33].target}.json").unlink()
    assembled, _ = assemble(days, STATIONS, cache)
    scored, skips = score_days(assembled)
    assert skips["price sum off"] == 1
    assert skips["prices not downloaded"] == 1
    assert len(scored) == 1


def test_bucket_without_a_price_at_entry_is_its_own_skip(tmp_path):
    cache = tmp_path / "cache"
    days = build(cache, ["KAAA"] * 33)
    path = cache / "prices" / "s" / f"{days[32].target}.json"
    body = read_json(path)
    first = days[32].buckets[0].yes_token
    body["history"][first] = [pt for pt in body["history"][first] if pt["t"] > body["entry_ts"]]
    write_json_atomic(path, body)
    scored, skips = score_days(assemble(days, STATIONS, cache)[0])
    assert skips["no price at entry"] == 1 and skips["prices not downloaded"] == 0
    assert [s.day.cd.slug for s in scored] == [days[31].slug]


def test_brier_rows_cover_every_bucket(world):
    _, _, scored, _, _ = world
    rows = brier_rows(scored)
    assert len(rows) == sum(len(s.day.cd.buckets) for s in scored)
    one = [r for r in rows if r["slug"] == scored[0].day.cd.slug]
    assert sum(r["market"] for r in one) == pytest.approx(1.0)
    assert sum(r["prob"] for r in one) == pytest.approx(1.0)
    assert sum(r["won"] for r in one) == 1


def test_bet_fields(world):
    _, _, _, bets, x = world
    assert set(x) >= {"series", "station", "slug", "target", "entry", "run", "bucket", "prob", "mid", "cost", "edge",
                      "won", "profit", "bias", "sigma", "n_past", "high_c"}
    assert x["edge"] >= 0.03
    assert x["profit"] == pytest.approx(2.0 / x["cost"] - 2.0 if x["won"] else -2.0)


def test_bets_and_buckets_carry_price_age(world):
    _, _, scored, bets, x = world
    assert x["price_age_min"] == 30  # write_prices puts the used point 30 min before entry
    assert x["max_price_age_min"] == 30
    assert {r["price_age_min"] for r in brier_rows(scored)} == {30}


def test_scored_days_carry_fit_health(world):
    _, _, scored, bets, x = world
    assert all(s.converged and not s.at_bound for s in scored)
    assert x["fit_ok"] is True

"""Golden snapshot of the frozen rule's picks on fixed synthetic worlds.

Generated from the code as of the harness review (before any harness fix). Harness work may add columns to bets
or new skip reasons, but must not change which days get scored, their probabilities and fits, or the bets.

Fitted values (bias, sigma, probabilities, and a bet's prob and edge) are compared to within TOL. The optimizer
uses finite-difference gradients, so last-bit float differences between machines (another OS, CPU or numpy build)
move where it stops by about 1e-7; measured at most 1.6e-7 in bias and 3.5e-8 in probabilities, with the picks
unchanged. TOL is about 60x that, and about 60x below the closest call in these worlds (world b: a best edge
6.7e-4 above the 3c bar, and a best edge 7.9e-4 ahead of the next bucket's). Everything else is exact: which days
are scored, n_past, which bets and buckets, the run, entry and high used, mids, costs and profits.

If this fails, a pick, a day or a value moved by more than noise: the rule's behaviour changed. Stop and explain
why, don't regenerate.

Regenerate only on purpose: PMSCAN_REGEN_GOLDEN=1 uv run pytest tests/weather/test_golden.py
The worlds are built here, not imported from test_backtest.py, so edits to that file can't move them.
"""

import json
import math
import os
import random
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from scipy.special import ndtr

from pmscan.rawio import write_json_atomic
from pmscan.weather.backtest import assemble, place_bets, score_days
from pmscan.weather.events import Bucket, CityDay
from pmscan.weather.forecasts import candidate_runs, entry_time, run_path
from pmscan.weather.stations import Station

UTC = timezone.utc
GOLDEN = Path(__file__).parent.parent / "fixtures" / "weather" / "golden_bets.json"
STATIONS = {
    "KAAA": Station("KAAA", 40.0, -90.0, "America/Chicago"),
    "EGGG": Station("EGGG", 51.0, 0.0, "Europe/London"),
    "KFFF": Station("KFFF", 42.0, -88.0, "America/Chicago"),
    "RJTT": Station("RJTT", 35.5, 139.8, "Asia/Tokyo"),
    "RJAA": Station("RJAA", 35.8, 140.4, "Asia/Tokyo"),
}


def _c_buckets(tag, winner_c):
    out = [Bucket("9°C or below", -math.inf, 9.5, "C", f"{tag}-lo", None)]
    out += [Bucket(f"{v}°C", v - 0.5, v + 0.5, "C", f"{tag}-{v}", None) for v in range(10, 31)]
    out += [Bucket("31°C or higher", 30.5, math.inf, "C", f"{tag}-hi", None)]
    return tuple(replace(b, won=b.lo <= winner_c < b.hi) for b in out)


def _f_buckets(tag, winner_f):
    out = [Bucket("49°F or below", -math.inf, 49.5, "F", f"{tag}-lo", None)]
    out += [Bucket(f"{v}-{v + 1}°F", v - 0.5, v + 1.5, "F", f"{tag}-{v}", None) for v in range(50, 90, 2)]
    out += [Bucket("90°F or higher", 89.5, math.inf, "F", f"{tag}-hi", None)]
    return tuple(replace(b, won=b.lo <= winner_f < b.hi) for b in out)


def _day_end(target, tz):
    return datetime.combine(target + timedelta(days=1), time(0), tzinfo=ZoneInfo(tz)).astimezone(UTC)


def _hourly(run, value):
    return {
        "time": [(run + timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M") for h in range(96)],
        "temperature_2m": [value] * 96,
    }


def _market(mu, sigma, buckets):
    return [float(ndtr((b.hi - mu) / sigma) - ndtr((b.lo - mu) / sigma)) for b in buckets]


def _write_prices(cache, cd, entry, mids, at_entry):
    """An older point 3h before entry, the price used (at entry or 30 min before), and a later point that must
    never be used."""
    ts = int(entry.timestamp())
    last = ts if at_entry else ts - 1800
    later = mids[5:] + mids[:5]
    history = {
        b.yes_token: [{"t": ts - 3 * 3600, "p": 0.5}, {"t": last, "p": m}, {"t": ts + 1800, "p": a}]
        for b, m, a in zip(cd.buckets, mids, later)
    }
    write_json_atomic(cache / "prices" / cd.series / f"{cd.target}.json", {"entry_ts": ts, "history": history})


def build(cache, codes, series, start, seed, unit="C", fallback_every=0, lag_hours=8.0, market_sigma=3.0):
    """One city-day per code, consecutive dates. True high = forecast + 1.0 + N(0, 1) in °C. Mids are a normal
    around forecast + 1 (wide by default, so the model finds edges). A newer, forbidden run with +10 °C is always cached.
    Every `fallback_every`-th day has its allowed run cached as unavailable and uses the 6h-older one."""
    rng = random.Random(seed)
    days = []
    for k, code in enumerate(codes):
        st = STATIONS[code]
        target = start + timedelta(days=k)
        entry = entry_time(target, st.tz)
        f = round(rng.uniform(14, 24), 1)
        truth = f + 1.0 + rng.gauss(0, 1.0)
        lag = timedelta(minutes=rng.uniform(5, lag_hours * 60))
        if unit == "C":
            buckets = _c_buckets(f"{series}{target}", math.floor(truth + 0.5))
            mids = _market(f + 1.0, market_sigma, buckets)
        else:
            buckets = _f_buckets(f"{series}{target}", math.floor(truth * 9 / 5 + 32 + 0.5))
            mids = _market((f + 1.0) * 9 / 5 + 32, market_sigma * 1.8, buckets)
        cd = CityDay(series, f"{series}-{target}", target, code, buckets, _day_end(target, st.tz) + lag, 0.01)
        run = candidate_runs(entry)[0]
        if fallback_every and k % fallback_every == fallback_every - 1:
            write_json_atomic(run_path(cache, code, run), {"unavailable": "not available"})
            older = run - timedelta(hours=6)
            write_json_atomic(run_path(cache, code, older), _hourly(older, f))
        else:
            write_json_atomic(run_path(cache, code, run), _hourly(run, f))
        write_json_atomic(run_path(cache, code, run + timedelta(hours=6)), _hourly(run + timedelta(hours=6), f + 10))
        _write_prices(cache, cd, entry, mids, at_entry=k % 2 == 0)
        days.append(cd)
    return days


def world_a(cache):
    """The same shape as test_backtest's world: Chicago and London, °C."""
    return (build(cache, ["KAAA"] * 45, "s", date(2026, 6, 1), seed=0)
            + build(cache, ["EGGG"] * 45, "t", date(2026, 6, 1), seed=1))


def world_b(cache):
    """°F with fallback runs and two price problems, plus Tokyo with a station change and a tighter market,
    so some days have no bet and the 2c and 4c picks differ."""
    f_days = build(cache, ["KFFF"] * 60, "f", date(2026, 9, 1), seed=2, unit="F", fallback_every=7)
    sum_off = f_days[40]
    entry = entry_time(sum_off.target, "America/Chicago")
    _write_prices(cache, sum_off, entry, [0.5] * len(sum_off.buckets), at_entry=True)
    (cache / "prices" / "f" / f"{f_days[45].target}.json").unlink()
    j_days = build(cache, ["RJTT"] * 40 + ["RJAA"] * 35, "j", date(2026, 5, 1), seed=3, lag_hours=2.0,
                   market_sigma=1.3)
    return f_days + j_days


WORLDS = {"a": world_a, "b": world_b}
BET_FIELDS_TODAY = ["series", "station", "slug", "target", "entry", "run", "high_c", "bias", "sigma", "n_past",
                    "bucket", "prob", "mid", "cost", "edge", "won", "profit"]


def _plain(v):
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return v


def snapshot(cache) -> dict:
    city_days = WORLDS[cache.name](cache)
    assembled, _ = assemble(city_days, STATIONS, cache)
    scored, _ = score_days(assembled)
    out = {
        "scored": {s.day.cd.slug: {"probs": list(map(float, s.probs)), "bias": s.bias, "sigma": s.sigma,
                                   "n_past": s.n_past} for s in scored},
    }
    for name, added in (("bets_2c", 0.02), ("bets_4c", 0.04)):
        out[name] = {b["slug"]: {k: _plain(b[k]) for k in BET_FIELDS_TODAY} for b in place_bets(scored, added)}
    return out


TOL = 1e-5  # optimizer noise across machines is about 1e-7, see the module docstring
FITTED = {"bias", "sigma", "prob", "edge"}


def _approx(x, key=None):
    if not isinstance(x, float):
        return x
    if key in FITTED:
        return pytest.approx(x, abs=TOL)
    return pytest.approx(x, rel=1e-9, abs=1e-12)


@pytest.mark.parametrize("name", sorted(WORLDS))
def test_golden(tmp_path, name):
    got = snapshot(tmp_path / name)
    if os.environ.get("PMSCAN_REGEN_GOLDEN") == "1":
        saved = json.loads(GOLDEN.read_text(encoding="utf-8")) if GOLDEN.exists() else {}
        saved["bet_fields"] = BET_FIELDS_TODAY
        saved[name] = got
        GOLDEN.write_text(json.dumps(saved, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        pytest.skip("golden file regenerated")
    want = json.loads(GOLDEN.read_text(encoding="utf-8"))[name]
    fields = json.loads(GOLDEN.read_text(encoding="utf-8"))["bet_fields"]

    assert set(got["scored"]) == set(want["scored"])
    for slug, w in want["scored"].items():
        g = got["scored"][slug]
        assert g["n_past"] == w["n_past"], slug
        assert g["bias"] == _approx(w["bias"], "bias"), slug
        assert g["sigma"] == _approx(w["sigma"], "sigma"), slug
        assert g["probs"] == pytest.approx(w["probs"], abs=TOL), slug

    for which in ("bets_2c", "bets_4c"):
        assert want[which], f"{which} is empty, so the snapshot doesn't exercise choose()"
        assert set(got[which]) == set(want[which]), which
        for slug, w in want[which].items():
            g = got[which][slug]
            for k in fields:  # only fields that existed when the snapshot was taken; new columns are fine
                assert g[k] == _approx(w[k], k), (which, slug, k)

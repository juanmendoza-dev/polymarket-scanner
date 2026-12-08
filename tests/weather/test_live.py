import copy
import csv
import json
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
import pytest

from conftest import load_fixture
from pmscan.http import Http
from pmscan.rawio import write_json_atomic
from pmscan.weather import live
from pmscan.weather.forecasts import candidate_runs, entry_time, run_path
from test_commands import tz_reply, weather_cfg
from test_http import CFG

UTC = timezone.utc
CHICAGO = load_fixture("weather/closed_events.json")[0]
OPEN_EVENT = load_fixture("weather_event.json")  # Chicago, Dec 8, buckets 37°F or below .. 56°F or higher
FORECAST_C = 8.0  # 46.4°F, inside "46-47°F"
NOW_COMPARABLE = datetime(2026, 12, 7, 23, 30, tzinfo=UTC)  # 17:30 in Chicago, 30 min before entry


def hourly(run, value=FORECAST_C):
    return {
        "time": [(run + timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M") for h in range(96)],
        "temperature_2m": [value] * 96,
    }


def closed_history(cache, days=35, last=date(2026, 12, 5)):
    """Chicago days whose winner was always the bucket the forecast pointed at, with forecasts cached."""
    events = []
    for k in range(days):
        target = last - timedelta(days=k)
        e = copy.deepcopy(CHICAGO)
        e["slug"] = f"chicago-{target}"
        e["eventDate"] = str(target)
        closed = datetime.combine(target + timedelta(days=1), time(8), tzinfo=UTC).isoformat()
        e["closedTime"] = closed
        for m in e["markets"]:
            m["closedTime"] = closed
            won = m["groupItemTitle"] == "46-47°F"
            m["outcomePrices"] = json.dumps(["1", "0"] if won else ["0", "1"])
        events.append(e)
        run = candidate_runs(entry_time(target, "America/Chicago"))[0]
        write_json_atomic(run_path(cache, "KORD", run), hourly(run))
    write_json_atomic(cache / "events" / "closed" / "chicago-daily-weather.json", events)
    write_json_atomic(cache / "events" / "closed" / "london-daily-weather.json", [])


def book(token, bid, ask, ask_size=500):
    return {"asset_id": token, "bids": [{"price": str(bid), "size": "100"}],
            "asks": [{"price": str(ask), "size": str(ask_size)}], "timestamp": "1"}


def live_api(ask=0.10):
    calls = []

    def handler(req):
        calls.append(req)
        host, p = req.url.host, req.url.params
        if host == "gamma-api.polymarket.com" and req.url.path == "/events":
            if p.get("slug"):
                return httpx.Response(200, json=[])
            return httpx.Response(200, json=[OPEN_EVENT] if p["series_slug"] == "chicago-daily-weather" else [])
        if host == "aviationweather.gov":
            return httpx.Response(200, json=load_fixture("weather/stationinfo.json"))
        if host == "api.open-meteo.com":
            return tz_reply(req)
        if host == "single-runs-api.open-meteo.com":
            fc = hourly(datetime.fromisoformat(p["run"]))
            return httpx.Response(200, json={"hourly": fc})
        if host == "clob.polymarket.com" and req.url.path == "/books":
            ids = [t["token_id"] for t in json.loads(req.content)]
            return httpx.Response(200, json=[book(t, round(ask - 0.02, 3), ask) for t in ids])
        return httpx.Response(404)

    return httpx.MockTransport(handler), calls


async def run_check(tmp_path, now, ask=0.10):
    cfg = weather_cfg(tmp_path)
    closed_history(tmp_path / "cache")
    transport, _ = live_api(ask)
    async with Http(CFG, transport=transport) as http:
        return await live.check(cfg, http, now)


@pytest.mark.anyio
async def test_check_picks_the_forecast_bucket(tmp_path):
    picks, _ = await run_check(tmp_path, NOW_COMPARABLE)
    assert len(picks) == 1
    p = picks[0]
    assert p["slug"] == OPEN_EVENT["slug"]
    assert p["bucket"] == "46-47°F"
    assert p["ask"] == pytest.approx(0.10)
    assert p["fee"] == pytest.approx(0.01 * 0.10 * 0.90)
    assert p["cost"] == pytest.approx(0.10 + 0.01 * 0.10 * 0.90)
    assert p["edge"] == pytest.approx(p["prob"] - p["cost"])
    assert p["fillable_usd"] == pytest.approx(50.0)  # 500 shares at 0.10
    assert p["run"] == "2026-12-07T12"  # latest run started 8h+ before 23:30Z
    assert p["comparable"] is True
    assert p["minutes_from_entry"] == -30
    assert p["n_past"] == 35
    assert p["stake"] == 2.0
    assert p["result"] == ""


@pytest.mark.anyio
async def test_check_far_from_entry_is_not_comparable(tmp_path):
    picks, _ = await run_check(tmp_path, datetime(2026, 12, 7, 15, tzinfo=UTC))  # 09:00 in Chicago
    assert picks[0]["comparable"] is False
    assert picks[0]["minutes_from_entry"] == -540


@pytest.mark.anyio
async def test_check_only_looks_at_tomorrow(tmp_path):
    picks, skips = await run_check(tmp_path, datetime(2026, 12, 8, 12, tzinfo=UTC))  # Dec 8 is today in Chicago
    assert picks == []
    assert skips["not tomorrow"] == 1


@pytest.mark.anyio
async def test_check_no_edge_no_pick(tmp_path):
    picks, skips = await run_check(tmp_path, NOW_COMPARABLE, ask=0.95)  # mids sum way over 1.10
    assert picks == []
    assert skips["price sum off"] == 1


def _pick(slug="e1", comparable=True, bucket="46-47°F"):
    return {c: "" for c in live.COLUMNS} | {"slug": slug, "comparable": comparable, "bucket": bucket, "prob": 0.5}


def test_append_picks_never_duplicates_or_rewrites(tmp_path):
    path = tmp_path / "paper.csv"
    assert live.append_picks(path, [_pick()]) == 1
    before = path.read_bytes()
    assert live.append_picks(path, [_pick(bucket="48-49°F")]) == 0  # same event, same comparability
    assert path.read_bytes() == before
    assert live.append_picks(path, [_pick(comparable=False), _pick(slug="e2")]) == 2
    assert path.read_bytes().startswith(before)
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    assert [r["slug"] for r in rows] == ["e1", "e1", "e2"]
    assert rows[0]["bucket"] == "46-47°F"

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
from pmscan.weather.events import parse_event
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
        e["slug"] = e["id"] = f"chicago-{target}"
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


META = {"last_run_initialisation_time": 1796990400, "last_run_availability_time": 1797016320,
        "temporal_resolution_seconds": 10800}


def live_api(ask=0.10, tail_ask=None, meta_status=200):
    calls = []
    buckets = parse_event(OPEN_EVENT, closed=False).buckets
    tails = {buckets[0].yes_token, buckets[-1].yes_token} if tail_ask is not None else set()

    def handler(req):
        calls.append(req)
        host, p = req.url.host, req.url.params
        if host == "gamma-api.polymarket.com" and req.url.path == "/events":
            if p.get("slug"):
                return httpx.Response(200, json=[])
            return httpx.Response(200, json=[OPEN_EVENT] if p["series_slug"] == "chicago-daily-weather" else [])
        if host == "aviationweather.gov":
            return httpx.Response(200, json=load_fixture("weather/stationinfo.json"))
        if host == "api.open-meteo.com" and req.url.path == "/data/ecmwf_ifs025/static/meta.json":
            return httpx.Response(meta_status, json=META if meta_status == 200 else {"error": True})
        if host == "api.open-meteo.com":
            return tz_reply(req)
        if host == "single-runs-api.open-meteo.com":
            fc = hourly(datetime.fromisoformat(p["run"]))
            return httpx.Response(200, json={"utc_offset_seconds": 0, "hourly_units": {"temperature_2m": "°C"},
                                             "hourly": fc})
        if host == "clob.polymarket.com" and req.url.path == "/books":
            ids = [t["token_id"] for t in json.loads(req.content)]
            return httpx.Response(
                200,
                json=[
                    {"asset_id": t, "bids": [], "asks": [{"price": str(tail_ask), "size": "1000"}], "timestamp": "1"}
                    if t in tails else book(t, round(ask - 0.02, 3), ask)
                    for t in ids
                ],
            )
        return httpx.Response(404)

    return httpx.MockTransport(handler), calls


async def run_check(tmp_path, now, ask=0.10, tail_ask=None, meta_status=200):
    cfg = weather_cfg(tmp_path)
    closed_history(tmp_path / "cache")
    transport, _ = live_api(ask, tail_ask, meta_status)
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


@pytest.mark.anyio
async def test_check_reads_a_missing_bid_as_zero(tmp_path):
    """Tail buckets often have only a 0.1c ask. Polymarket's mid (and so the backtest's price) is then ask / 2."""
    picks, skips = await run_check(tmp_path, NOW_COMPARABLE, ask=0.12, tail_ask=0.001)
    assert skips["no two-sided book"] == 0
    assert [p["bucket"] for p in picks] == ["46-47°F"]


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


def _rows(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def score_api():
    by_slug = {CHICAGO["slug"]: CHICAGO, OPEN_EVENT["slug"]: OPEN_EVENT}
    calls = []

    def handler(req):
        calls.append(req)
        assert req.url.path == "/events"
        e = by_slug.get(req.url.params["slug"])
        return httpx.Response(200, json=[e] if e else [])

    return httpx.MockTransport(handler), calls


@pytest.mark.anyio
async def test_score_fills_results_and_keeps_picks(tmp_path):
    path = tmp_path / "paper.csv"
    resolved = _pick(slug=CHICAGO["slug"], bucket="52-53°F") | {"cost": 0.4, "stake": 2.0}
    lost = _pick(slug=CHICAGO["slug"], comparable=False, bucket="50-51°F") | {"cost": 0.25, "stake": 2.0}
    still_open = _pick(slug=OPEN_EVENT["slug"]) | {"cost": 0.3, "stake": 2.0}
    live.append_picks(path, [resolved, lost, still_open])
    before = _rows(path)

    transport, calls = score_api()
    now = datetime(2026, 12, 9, 12, tzinfo=UTC)
    async with Http(CFG, transport=transport) as http:
        assert await live.score(http, path, now) == 2
        n = len(calls)
        assert await live.score(http, path, now) == 0
    assert len(calls) == n + 1  # only the still-open event is asked about again

    after = _rows(path)
    results = {"result", "profit", "scored_at"}
    for b, a in zip(before, after):
        assert {k: v for k, v in a.items() if k not in results} == {k: v for k, v in b.items() if k not in results}
    assert (after[0]["result"], float(after[0]["profit"])) == ("won", pytest.approx(3.0))
    assert (after[1]["result"], float(after[1]["profit"])) == ("lost", pytest.approx(-2.0))
    assert after[0]["scored_at"] == now.isoformat(timespec="seconds")
    assert after[2]["result"] == "" and after[2]["profit"] == ""
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")


@pytest.mark.anyio
async def test_score_without_paper_log(tmp_path):
    transport, _ = score_api()
    async with Http(CFG, transport=transport) as http:
        assert await live.score(http, tmp_path / "paper.csv", datetime(2026, 12, 9, tzinfo=UTC)) == 0


@pytest.mark.anyio
async def test_check_ignores_history_without_resolution_time(tmp_path):
    cache = tmp_path / "cache"
    closed_history(cache)
    path = cache / "events" / "closed" / "chicago-daily-weather.json"
    events = json.loads(path.read_text(encoding="utf-8"))
    events[0].pop("closedTime")
    for m in events[0]["markets"]:
        m.pop("closedTime")
    write_json_atomic(path, events)
    transport, _ = live_api()
    async with Http(CFG, transport=transport) as http:
        picks, _ = await live.check(weather_cfg(tmp_path), http, NOW_COMPARABLE)
    assert picks[0]["n_past"] == 34


COLUMNS_AS_OF_2026_12_09 = [
    "logged_at", "slug", "series", "station", "target", "run", "high_c", "bias", "sigma", "n_past", "bucket",
    "prob", "ask", "fee", "cost", "edge", "fillable_usd", "stake", "comparable", "minutes_from_entry",
    "result", "profit", "scored_at",
]


def test_paper_log_columns_never_change():
    assert live.COLUMNS == COLUMNS_AS_OF_2026_12_09


@pytest.mark.anyio
async def test_check_logs_when_the_newest_run_became_available(tmp_path):
    picks, _ = await run_check(tmp_path, NOW_COMPARABLE)
    assert len(picks) == 1
    lines = (tmp_path / "cache" / "checks" / "run_availability.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(l) for l in lines] == [{"checked_at": "2026-12-07T23:30:00+00:00",
                                                "last_run_initialisation_time": 1796990400,
                                                "last_run_availability_time": 1797016320}]
    await run_check(tmp_path, NOW_COMPARABLE)
    assert len((tmp_path / "cache" / "checks" / "run_availability.jsonl").read_text(encoding="utf-8").splitlines()) == 2


@pytest.mark.anyio
async def test_check_carries_on_when_the_metadata_fails(tmp_path, capsys):
    picks, _ = await run_check(tmp_path, NOW_COMPARABLE, meta_status=500)
    assert len(picks) == 1
    assert "couldn't log ECMWF run availability" in capsys.readouterr().out
    assert not (tmp_path / "cache" / "checks" / "run_availability.jsonl").exists()

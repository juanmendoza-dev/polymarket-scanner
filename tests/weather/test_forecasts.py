import json
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest

from conftest import load_fixture
from pmscan.http import Http, RequestFailed
from pmscan.rawio import write_json_atomic
from pmscan.weather.forecasts import (
    QuotaExhausted,
    candidate_runs,
    daily_high,
    download_forecasts,
    ensure_forecast,
    entry_time,
    load_forecast,
    run_path,
)
from pmscan.weather.stations import Station
from test_http import CFG

UTC = timezone.utc
KORD = Station("KORD", 41.96017, -87.93161, "America/Chicago")
SINGLE_RUN = load_fixture("weather/single_run.json")


def utc(*a):
    return datetime(*a, tzinfo=UTC)


def series(start: datetime, values: list) -> dict:
    return {
        "time": [(start + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(len(values))],
        "temperature_2m": values,
    }


def test_entry_time_is_18_local_day_before():
    assert entry_time(date(2026, 7, 1), "America/Chicago") == utc(2026, 6, 30, 23)
    assert entry_time(date(2026, 7, 1), "Asia/Tokyo") == utc(2026, 6, 30, 9)
    assert entry_time(date(2026, 12, 8), "America/Chicago") == utc(2026, 12, 8, 0)


def test_candidate_runs_start_8h_before_entry():
    assert candidate_runs(utc(2026, 6, 30, 23)) == [utc(2026, 6, 30, 12), utc(2026, 6, 30, 6), utc(2026, 6, 30, 0)]
    assert candidate_runs(utc(2026, 6, 30, 9)) == [utc(2026, 6, 30, 0), utc(2026, 6, 29, 18), utc(2026, 6, 29, 12)]
    assert candidate_runs(utc(2026, 6, 30, 20))[0] == utc(2026, 6, 30, 12)  # exactly 8h counts


def test_later_run_never_used(tmp_path):
    """Leak test: a run started less than 8h before entry is in the cache but must not be picked."""
    entry = utc(2026, 6, 30, 23)
    write_json_atomic(run_path(tmp_path, "KORD", utc(2026, 6, 30, 12)), series(utc(2026, 6, 30, 12), [20.0] * 96))
    write_json_atomic(run_path(tmp_path, "KORD", utc(2026, 6, 30, 18)), series(utc(2026, 6, 30, 18), [40.0] * 96))
    run, fc = load_forecast(tmp_path, "KORD", entry)
    assert run == utc(2026, 6, 30, 12)
    assert daily_high(fc, date(2026, 7, 1), KORD.tz) == 20.0


def test_unavailable_run_falls_back_to_earlier(tmp_path):
    entry = utc(2026, 6, 30, 23)
    write_json_atomic(run_path(tmp_path, "KORD", utc(2026, 6, 30, 12)), {"unavailable": "not available"})
    write_json_atomic(run_path(tmp_path, "KORD", utc(2026, 6, 30, 6)), series(utc(2026, 6, 30, 6), [1.0] * 96))
    assert load_forecast(tmp_path, "KORD", entry)[0] == utc(2026, 6, 30, 6)


def test_not_downloaded_is_none(tmp_path):
    assert load_forecast(tmp_path, "KORD", utc(2026, 6, 30, 23)) is None


def serve(handler):
    calls = []

    def recording(req):
        calls.append(req)
        return handler(req)

    return httpx.MockTransport(recording), calls


def not_available(req):
    if req.url.params["run"] == "2026-06-30T12:00":
        return httpx.Response(400, json={"error": True, "reason": "The requested model run is not available."})
    return httpx.Response(200, json=SINGLE_RUN)


@pytest.mark.anyio
async def test_ensure_fetches_and_caches(tmp_path):
    transport, calls = serve(lambda req: httpx.Response(200, json=SINGLE_RUN))
    async with Http(CFG, transport=transport) as http:
        run, fc = await ensure_forecast(http, tmp_path, KORD, utc(2026, 6, 30, 23), now=utc(2026, 12, 8))
        again = await ensure_forecast(http, tmp_path, KORD, utc(2026, 6, 30, 23), now=utc(2026, 12, 8))
    assert run == utc(2026, 6, 30, 12)
    assert again == (run, fc)
    assert len(calls) == 1
    p = calls[0].url.params
    assert (p["models"], p["hourly"], p["timezone"], p["run"]) == ("ecmwf_ifs025", "temperature_2m", "GMT", "2026-06-30T12:00")
    assert float(p["latitude"]) == KORD.lat
    assert fc["temperature_2m"] == SINGLE_RUN["hourly"]["temperature_2m"]


@pytest.mark.anyio
async def test_old_unavailable_run_is_cached(tmp_path):
    transport, calls = serve(not_available)
    async with Http(CFG, transport=transport) as http:
        run, _ = await ensure_forecast(http, tmp_path, KORD, utc(2026, 6, 30, 23), now=utc(2026, 12, 8))
    assert run == utc(2026, 6, 30, 6)
    assert "unavailable" in json.loads(run_path(tmp_path, "KORD", utc(2026, 6, 30, 12)).read_text(encoding="utf-8"))


@pytest.mark.anyio
async def test_fresh_unavailable_run_is_not_cached(tmp_path):
    """A run under 24h old may just be unpublished yet; don't remember it as missing."""
    transport, _ = serve(not_available)
    async with Http(CFG, transport=transport) as http:
        run, _ = await ensure_forecast(http, tmp_path, KORD, utc(2026, 6, 30, 23), now=utc(2026, 7, 1, 2))
    assert run == utc(2026, 6, 30, 6)
    assert not run_path(tmp_path, "KORD", utc(2026, 6, 30, 12)).exists()


@pytest.mark.anyio
async def test_other_400_is_an_error(tmp_path):
    transport, _ = serve(lambda req: httpx.Response(400, json={"error": True, "reason": "Latitude must be in range"}))
    async with Http(CFG, transport=transport) as http:
        with pytest.raises(Exception, match="Latitude"):
            await ensure_forecast(http, tmp_path, KORD, utc(2026, 6, 30, 23), now=utc(2026, 12, 8))
    assert not any(tmp_path.rglob("*.json"))


def test_daily_high_spring_forward_day_has_23_hours():
    # Chicago 2026-03-08: local day = 06:00Z Mar 8 .. 05:00Z Mar 9 (exclusive), 23 hours
    start = utc(2026, 3, 7)
    rising = series(start, [float(i) for i in range(96)])
    falling = series(start, [float(-i) for i in range(96)])
    assert daily_high(rising, date(2026, 3, 8), "America/Chicago") == 52.0  # 04:00Z Mar 9
    assert daily_high(falling, date(2026, 3, 8), "America/Chicago") == -30.0  # 06:00Z Mar 8


def test_daily_high_fall_back_day_has_25_hours():
    # Chicago 2026-11-01: local day = 05:00Z Nov 1 .. 06:00Z Nov 2 (exclusive), 25 hours
    start = utc(2026, 10, 31)
    assert daily_high(series(start, [float(i) for i in range(96)]), date(2026, 11, 1), "America/Chicago") == 53.0
    assert daily_high(series(start, [float(-i) for i in range(96)]), date(2026, 11, 1), "America/Chicago") == -29.0


def test_daily_high_null_inside_day_is_none_outside_is_fine():
    start = utc(2026, 6, 30)
    vals = [10.0] * 96
    vals[0] = None  # 00:00Z Jun 30, outside Jul 1 Chicago
    assert daily_high(series(start, vals), date(2026, 7, 1), "America/Chicago") == 10.0
    vals[30] = None  # 06:00Z Jul 1 = 01:00 CDT Jul 1
    assert daily_high(series(start, vals), date(2026, 7, 1), "America/Chicago") is None


def test_daily_high_series_ends_early_is_none():
    fc = series(utc(2026, 6, 30), [10.0] * 40)  # stops at 15:00Z Jul 1
    assert daily_high(fc, date(2026, 7, 1), "America/Chicago") is None


@pytest.mark.anyio
async def test_daily_quota_stops_and_keeps_files(tmp_path):
    def handler(req):
        if req.url.params["run"].startswith("2026-07-01"):
            return httpx.Response(429, json={"error": True, "reason": "Daily API request limit exceeded. Please try again tomorrow."})
        return httpx.Response(200, json=SINGLE_RUN)

    transport, _ = serve(handler)
    jobs = [(KORD, utc(2026, 7, 1, 23)), (KORD, utc(2026, 6, 30, 23))]  # out of order on purpose
    async with Http(CFG, transport=transport) as http:
        with pytest.raises(QuotaExhausted):
            await download_forecasts(http, tmp_path, jobs, now=utc(2026, 12, 8), max_calls=None)
    assert run_path(tmp_path, "KORD", utc(2026, 6, 30, 12)).exists()  # oldest went first and stayed


@pytest.mark.anyio
async def test_download_respects_call_budget(tmp_path):
    transport, calls = serve(lambda req: httpx.Response(200, json=SINGLE_RUN))
    jobs = [(KORD, utc(2026, 6, d, 23)) for d in range(1, 11)]
    async with Http(CFG, transport=transport) as http:
        counts = await download_forecasts(http, tmp_path, jobs, now=utc(2026, 12, 8), max_calls=3)
    assert len(calls) == 3
    assert counts["fetched"] == len(calls)
    assert counts["stopped_at_budget"] is True


@pytest.mark.anyio
async def test_open_meteo_gets_one_request_at_a_time(tmp_path):
    """Open-Meteo answers 429 "Too many concurrent requests" to parallel calls."""
    import asyncio

    inflight, peak = 0, 0

    async def handler(req):
        nonlocal inflight, peak
        inflight += 1
        peak = max(peak, inflight)
        await asyncio.sleep(0.01)
        inflight -= 1
        return httpx.Response(200, json=SINGLE_RUN)

    jobs = [(KORD, utc(2026, 6, d, 23)) for d in range(1, 9)]
    async with Http(CFG, transport=httpx.MockTransport(handler)) as http:
        counts = await download_forecasts(http, tmp_path, jobs, now=utc(2026, 12, 8), max_calls=None)
    assert counts["ok"] == 8
    assert peak == 1


@pytest.mark.anyio
async def test_waits_out_a_concurrency_429(tmp_path, monkeypatch):
    from pmscan.weather import forecasts

    waits = []

    async def no_sleep(s):
        waits.append(s)

    monkeypatch.setattr(forecasts.asyncio, "sleep", no_sleep)
    replies = iter([httpx.Response(429, json={"reason": "Too many concurrent requests", "error": True})] * 5)
    transport, _ = serve(lambda req: next(replies, httpx.Response(200, json=SINGLE_RUN)))
    async with Http(CFG, transport=transport) as http:
        run, _ = await forecasts.ensure_with_waits(http, tmp_path, KORD, utc(2026, 6, 30, 23), utc(2026, 12, 8))
    assert run == utc(2026, 6, 30, 12)
    assert 65 in waits


@pytest.mark.anyio
async def test_daily_429_raises_quota(tmp_path):
    from pmscan.weather import forecasts

    reply = httpx.Response(429, json={"reason": "Daily API request limit exceeded. Please try again tomorrow."})
    transport, _ = serve(lambda req: reply)
    async with Http(CFG, transport=transport) as http:
        with pytest.raises(QuotaExhausted):
            await forecasts.ensure_with_waits(http, tmp_path, KORD, utc(2026, 6, 30, 23), utc(2026, 12, 8))


@pytest.mark.anyio
@pytest.mark.parametrize("change", [{"utc_offset_seconds": 3600}, {"hourly_units": {"temperature_2m": "°F"}},
                                    {"utc_offset_seconds": None}])
async def test_reply_that_isnt_gmt_and_celsius_is_refused(tmp_path, change):
    body = {**SINGLE_RUN, **change}
    transport, _ = serve(lambda req: httpx.Response(200, json=body))
    async with Http(CFG, transport=transport) as http:
        with pytest.raises(RequestFailed, match="isn't GMT and °C"):
            await ensure_forecast(http, tmp_path, KORD, utc(2026, 6, 30, 23), now=utc(2026, 12, 8))
    assert not any(tmp_path.rglob("*.json"))


@pytest.mark.anyio
async def test_a_refused_reply_counts_as_a_failed_download(tmp_path):
    body = {**SINGLE_RUN, "utc_offset_seconds": -21600}
    transport, _ = serve(lambda req: httpx.Response(200, json=body))
    async with Http(CFG, transport=transport) as http:
        counts = await download_forecasts(http, tmp_path, [(KORD, utc(2026, 6, 30, 23))], now=utc(2026, 12, 8),
                                          max_calls=None)
    assert counts["failed"] == 1

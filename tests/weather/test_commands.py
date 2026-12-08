from datetime import date, datetime, timezone

import httpx
import pytest

from conftest import load_fixture
from pmscan.http import Http
from pmscan.weather import commands
from pmscan.weather.forecasts import candidate_runs, entry_time, run_path
from test_http import CFG

CHICAGO, LONDON = load_fixture("weather/closed_events.json")
NOW = datetime(2026, 12, 8, 2, tzinfo=timezone.utc)


def weather_cfg(tmp_path):
    return {
        "http": CFG,
        "weather": {
            "series": ["chicago-daily-weather", "london-daily-weather"],
            "start_date": "2026-04-03",
            "cache_dir": str(tmp_path / "cache"),
            "backtest_dir": str(tmp_path / "backtest"),
            "paper_csv": str(tmp_path / "paper.csv"),
        },
    }


def offline_api():
    """Gamma, station lookup and Open-Meteo, served from fixtures."""
    events = {"chicago-daily-weather": [CHICAGO], "london-daily-weather": [LONDON]}
    calls = []

    def handler(req):
        calls.append(req)
        host, p = req.url.host, req.url.params
        if host == "gamma-api.polymarket.com" and req.url.path == "/events":
            return httpx.Response(200, json=events[p["series_slug"]] if p["closed"] == "true" else [])
        if host == "aviationweather.gov":
            return httpx.Response(200, json=load_fixture("weather/stationinfo.json"))
        if host == "api.open-meteo.com":
            return httpx.Response(200, json=load_fixture("weather/timezones.json"))
        if host == "single-runs-api.open-meteo.com":
            return httpx.Response(200, json=load_fixture("weather/single_run.json"))
        if host == "clob.polymarket.com" and req.url.path == "/batch-prices-history":
            return httpx.Response(200, json=load_fixture("weather/prices_london.json"))
        return httpx.Response(404)

    return httpx.MockTransport(handler), calls


@pytest.mark.anyio
async def test_download_caches_events_stations_and_forecasts(tmp_path):
    cfg = weather_cfg(tmp_path)
    cache = tmp_path / "cache"
    transport, calls = offline_api()
    async with Http(CFG, transport=transport) as http:
        result = await commands.download(cfg, http, NOW, refresh_events=False, max_forecast_calls=None)
    assert result["city_days"] == 2
    for code, tz, target in [("KORD", "America/Chicago", date(2026, 11, 16)), ("EGLC", "Europe/London", date(2026, 4, 20))]:
        run = candidate_runs(entry_time(target, tz))[0]
        assert run_path(cache, code, run).exists()
    assert (cache / "stations.json").exists()
    assert (cache / "prices" / "london-daily-weather" / "2026-04-20.json").exists()
    assert (cache / "prices" / "chicago-daily-weather" / "2026-11-16.json").exists()
    assert (cache / "events" / "closed" / "chicago-daily-weather.json").exists()


@pytest.mark.anyio
async def test_zero_forecast_budget_still_gets_prices(tmp_path):
    transport, calls = offline_api()
    async with Http(CFG, transport=transport) as http:
        await commands.download(weather_cfg(tmp_path), http, NOW, refresh_events=False, max_forecast_calls=0)
    assert not any(c.url.host == "single-runs-api.open-meteo.com" for c in calls)
    assert (tmp_path / "cache" / "prices" / "london-daily-weather" / "2026-04-20.json").exists()

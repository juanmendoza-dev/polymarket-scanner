from datetime import date, datetime, timedelta, timezone

import httpx
import pytest

from conftest import load_fixture
from pmscan.http import Http
from pmscan.rawio import read_json, write_json_atomic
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


def run_reply(run: str) -> dict:
    """The recorded single-run reply, re-timed to start at the requested run."""
    body = load_fixture("weather/single_run.json")
    start = datetime.fromisoformat(run)
    body["hourly"]["time"] = [(start + timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M") for h in range(96)]
    return body


def tz_reply(req) -> httpx.Response:
    """Time zones for the requested coordinates, nearest recorded location each."""
    recorded = load_fixture("weather/timezones.json")
    lats = [float(x) for x in req.url.params["latitude"].split(",")]
    body = [min(recorded, key=lambda r: abs(r["latitude"] - lat)) for lat in lats]
    return httpx.Response(200, json=body if len(body) > 1 else body[0])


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
            return tz_reply(req)
        if host == "single-runs-api.open-meteo.com":
            return httpx.Response(200, json=run_reply(p["run"]))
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


@pytest.mark.anyio
async def test_backtest_writes_summary_and_reruns_offline(tmp_path):
    cfg = weather_cfg(tmp_path)
    transport, calls = offline_api()
    async with Http(CFG, transport=transport) as http:
        path, v = await commands.backtest(cfg, http, NOW, refresh_events=False, max_forecast_calls=None)
        assert path == tmp_path / "backtest" / "summary.md"
        assert v == "Dead"  # two city-days, both still in warm-up, so no bets
        text = path.read_text(encoding="utf-8")
        assert "| warm-up | 2 |" in text
        assert "| city-days | 2 |" in text
        n = len(calls)
        await commands.backtest(cfg, http, NOW, refresh_events=False, max_forecast_calls=None)
    assert len(calls) == n  # everything came from the cache


def _offline_world(tmp_path, n=40):
    """test_backtest's synthetic world, run through commands.run_rule with no network at all."""
    from test_backtest import STATIONS, build

    cfg = weather_cfg(tmp_path)
    cache = tmp_path / "cache"
    days = build(cache, ["KAAA"] * n)
    return cfg, cache, days, STATIONS


VERDICT_WORDS = ("Promising", "Unclear", "Dead")


def test_complete_cache_gives_a_verdict(tmp_path):
    cfg, _, days, stations = _offline_world(tmp_path)
    path, v = commands.run_rule(cfg, days, {}, stations, {"forecasts": {}, "prices": {}}, NOW)
    text = path.read_text(encoding="utf-8")
    assert v in VERDICT_WORDS
    assert f"## Verdict: **{v}**" in text
    assert "| forecast runs not downloaded | 0 |" in text
    assert "| 2026-06 | 30 | 30 | 30 |" in text  # coverage by month
    assert "| bets at 2c added cost |" in text
    assert (tmp_path / "backtest" / "bets.csv").exists()


def test_missing_forecast_file_means_no_verdict(tmp_path):
    cfg, cache, days, stations = _offline_world(tmp_path)
    commands.run_rule(cfg, days, {}, stations, {}, NOW)  # a complete run first leaves result files behind
    entry = entry_time(days[35].target, "America/Chicago")
    run_path(cache, "KAAA", candidate_runs(entry)[0]).unlink()
    path, v = commands.run_rule(cfg, days, {}, stations, {}, NOW)
    text = path.read_text(encoding="utf-8")
    assert v == "Incomplete data, no verdict"
    assert "Incomplete data" in text
    assert not any(w in text for w in VERDICT_WORDS)
    assert "| forecast runs not downloaded | 1 |" in text
    assert "profit per bet" not in text and "## By month" not in text and "Brier" not in text  # no results at all
    assert "bets at" not in text  # not even how many bets the rule placed
    assert "| test days (priced, after warm-up) |" in text  # the sample size stays
    assert not (tmp_path / "backtest" / "bets.csv").exists()  # stale results removed


def test_price_file_holes_are_shown_but_dont_hold_back_the_verdict(tmp_path):
    cfg, cache, days, stations = _offline_world(tmp_path)
    path = cache / "prices" / "s" / f"{days[35].target}.json"
    body = read_json(path)
    body["history"].pop(days[35].buckets[0].yes_token)
    write_json_atomic(path, body)
    holes = "1 of 40 price files have at least one bucket with no history at all (1 buckets)"

    summary, v = commands.run_rule(cfg, days, {}, stations, {}, NOW)
    assert v in VERDICT_WORDS
    assert holes in summary.read_text(encoding="utf-8")

    run_path(cache, "KAAA", candidate_runs(entry_time(days[36].target, "America/Chicago"))[0]).unlink()
    summary, v = commands.run_rule(cfg, days, {}, stations, {}, NOW)
    assert v == "Incomplete data, no verdict"
    assert holes in summary.read_text(encoding="utf-8")  # the held-back summary shows them too


def test_allow_incomplete_shows_the_verdict_under_a_warning(tmp_path):
    cfg, cache, days, stations = _offline_world(tmp_path)
    (cache / "prices" / "s" / f"{days[35].target}.json").unlink()
    path, v = commands.run_rule(cfg, days, {}, stations, {}, NOW, allow_incomplete=True)
    text = path.read_text(encoding="utf-8")
    assert v in VERDICT_WORDS
    assert "Warning: incomplete data (price files not downloaded 1)" in text
    assert text.index("Warning: incomplete data") < text.index(f"## Verdict: **{v}**")


def test_failed_downloads_mean_no_verdict(tmp_path):
    cfg, _, days, stations = _offline_world(tmp_path)
    path, v = commands.run_rule(cfg, days, {}, stations, {"forecasts": {"failed": 2}, "prices": {}}, NOW)
    assert v == "Incomplete data, no verdict"
    assert "| forecast downloads failed | 2 |" in path.read_text(encoding="utf-8")

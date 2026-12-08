import httpx
import pytest

from conftest import load_fixture
from pmscan.http import Http
from pmscan.weather.stations import Station, load_stations
from test_http import CFG

INFO = load_fixture("weather/stationinfo.json")
TZ = load_fixture("weather/timezones.json")


def serve(tz_body=TZ):
    calls = []

    def handler(req):
        calls.append(req)
        if req.url.host == "aviationweather.gov":
            wanted = req.url.params["ids"].split(",")
            return httpx.Response(200, json=[s for s in INFO if s["icaoId"] in wanted])
        if req.url.host == "api.open-meteo.com":
            assert req.url.params["timezone"] == "auto"
            return httpx.Response(200, json=tz_body)
        return httpx.Response(404)

    return httpx.MockTransport(handler), calls


@pytest.mark.anyio
async def test_coordinates_and_timezone_then_cached(tmp_path):
    transport, calls = serve()
    path = tmp_path / "stations.json"
    async with Http(CFG, transport=transport) as http:
        got = await load_stations(http, {"EGLC", "KORD", "ZZZZ"}, path)
        assert got["KORD"] == Station("KORD", 41.96017, -87.93161, "America/Chicago")
        assert got["EGLC"].tz == "Europe/London"
        assert "ZZZZ" not in got
        n = len(calls)
        again = await load_stations(http, {"EGLC", "KORD", "ZZZZ"}, path)
    assert again == got
    assert len(calls) == n  # unknown codes are remembered too, so reruns stay offline


@pytest.mark.anyio
async def test_single_location_timezone_reply(tmp_path):
    transport, _ = serve(tz_body=TZ[1])
    async with Http(CFG, transport=transport) as http:
        got = await load_stations(http, {"KORD"}, tmp_path / "s.json")
    assert got["KORD"].tz == "America/Chicago"

import httpx
import pytest

from pmscan.http import CLOB, GAMMA, ClobForbidden, Http, RequestFailed

CFG = {
    "max_concurrency": 8,
    "gamma_rps_cap": 1000,
    "clob_rps_cap": 1000,
    "retries": 3,
    "backoff_base_s": 0,
    "user_agent": "Mozilla/5.0 (test)",
}


def make_http(handler):
    calls = []

    def recording(request):
        calls.append(request)
        return handler(request, len(calls))

    return Http(CFG, transport=httpx.MockTransport(recording)), calls


@pytest.mark.anyio
async def test_sends_user_agent():
    http, calls = make_http(lambda req, n: httpx.Response(200, json={}))
    async with http:
        await http.get_json(GAMMA + "/markets")
    assert calls[0].headers["user-agent"] == CFG["user_agent"]


@pytest.mark.anyio
async def test_retries_429_then_succeeds():
    http, calls = make_http(
        lambda req, n: httpx.Response(429) if n < 3 else httpx.Response(200, json={"ok": True})
    )
    async with http:
        assert await http.get_json(GAMMA + "/markets") == {"ok": True}
    assert len(calls) == 3


@pytest.mark.anyio
async def test_5xx_exhausts_retries():
    http, calls = make_http(lambda req, n: httpx.Response(503))
    async with http:
        with pytest.raises(RequestFailed):
            await http.get_json(GAMMA + "/markets")
    assert len(calls) == CFG["retries"] + 1


@pytest.mark.anyio
async def test_clob_403_fails_fast():
    http, calls = make_http(lambda req, n: httpx.Response(403))
    async with http:
        with pytest.raises(ClobForbidden, match="User-Agent"):
            await http.post_json(CLOB + "/books", [{"token_id": "1"}])
    assert len(calls) == 1


@pytest.mark.anyio
async def test_other_4xx_no_retry():
    http, calls = make_http(lambda req, n: httpx.Response(400))
    async with http:
        with pytest.raises(RequestFailed) as exc:
            await http.get_json(GAMMA + "/markets")
    assert exc.value.status == 400
    assert len(calls) == 1


@pytest.mark.anyio
async def test_decodes_utf8():
    body = '{"t": "46-47°F"}'.encode("utf-8")
    http, _ = make_http(lambda req, n: httpx.Response(200, content=body))
    async with http:
        assert (await http.get_json(GAMMA + "/x"))["t"] == "46-47°F"


@pytest.mark.anyio
async def test_dropped_connection_is_retried():
    def handler(req, n):
        if n == 1:
            raise httpx.ConnectError("reset", request=req)
        if n == 2:
            raise httpx.RemoteProtocolError("peer closed", request=req)
        return httpx.Response(200, json={"ok": 1})

    http, calls = make_http(handler)
    async with http:
        assert await http.get_json(GAMMA + "/x") == {"ok": 1}
    assert len(calls) == 3


@pytest.mark.anyio
async def test_non_json_200_is_retried():
    http, calls = make_http(
        lambda req, n: httpx.Response(200, content=b"<html>cf</html>") if n == 1 else httpx.Response(200, json=[1])
    )
    async with http:
        assert await http.get_json(GAMMA + "/x") == [1]
    assert len(calls) == 2


@pytest.mark.anyio
async def test_timeout_is_retried():
    def handler(req, n):
        if n == 1:
            raise httpx.ReadTimeout("slow", request=req)
        return httpx.Response(200, json={"ok": 1})

    http, calls = make_http(handler)
    async with http:
        assert await http.get_json(GAMMA + "/x") == {"ok": 1}
    assert len(calls) == 2


@pytest.mark.anyio
async def test_error_body_kept():
    body = {"error": True, "reason": "The requested model run is not available"}
    http, _ = make_http(lambda req, n: httpx.Response(400, json=body))
    async with http:
        with pytest.raises(RequestFailed) as exc:
            await http.get_json("https://single-runs-api.open-meteo.com/v1/forecast")
    assert "not available" in exc.value.body


def test_openmeteo_host_is_rate_limited():
    http = Http({**CFG, "openmeteo_rps_cap": 1.3, "aviationweather_rps_cap": 2})
    assert http.buckets["single-runs-api.open-meteo.com"] is http.buckets["api.open-meteo.com"]
    assert http.buckets["single-runs-api.open-meteo.com"].interval == pytest.approx(1 / 1.3)
    assert "aviationweather.gov" in http.buckets


@pytest.mark.anyio
async def test_tests_cannot_reach_the_network():
    async with Http(CFG) as http:
        with pytest.raises(RuntimeError, match="network"):
            await http.get_json(GAMMA + "/markets")

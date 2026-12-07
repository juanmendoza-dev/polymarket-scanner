import httpx
import pytest

from pmscan import gamma
from pmscan.http import Http
from pmscan.rawio import read_jsonl
from test_http import CFG


def serve_pages(pages):
    """MockTransport serving keyset pages keyed by after_cursor (None = first)."""
    calls = []

    def handler(req):
        calls.append(req)
        return httpx.Response(200, json=pages[req.url.params.get("after_cursor")])

    return httpx.MockTransport(handler), calls


def page(ids, next_cursor=None, title="x"):
    body = {"markets": [{"id": i, "groupItemTitle": title} for i in ids]}
    if next_cursor:
        body["next_cursor"] = next_cursor
    return body


@pytest.mark.anyio
async def test_follows_cursor_until_absent(tmp_path):
    transport, calls = serve_pages({None: page(["1", "2"], "c2"), "c2": page(["3"])})
    async with Http(CFG, transport=transport) as http:
        markets = await gamma.list_markets(http, tmp_path / "m.jsonl")
    assert [m["id"] for m in markets] == ["1", "2", "3"]
    assert len(calls) == 2
    assert calls[1].url.params["after_cursor"] == "c2"
    assert calls[0].url.params["closed"] == "false"
    assert calls[0].url.params["limit"] == "100"
    assert calls[0].url.params["include_tag"] == "true"


@pytest.mark.anyio
async def test_limit_pages(tmp_path):
    transport, calls = serve_pages(
        {None: page(["1"], "c2"), "c2": page(["2"], "c3"), "c3": page(["3"])}
    )
    async with Http(CFG, transport=transport) as http:
        await gamma.list_markets(http, tmp_path / "m.jsonl", limit_pages=2)
    assert len(calls) == 2


@pytest.mark.anyio
async def test_dedupes_market_ids_across_pages(tmp_path):
    transport, _ = serve_pages({None: page(["6", "7"], "c2"), "c2": page(["7", "8"])})
    async with Http(CFG, transport=transport) as http:
        markets = await gamma.list_markets(http, tmp_path / "m.jsonl")
    assert [m["id"] for m in markets] == ["6", "7", "8"]


@pytest.mark.anyio
async def test_raw_jsonl_utf8(tmp_path):
    raw = tmp_path / "raw" / "markets.jsonl"
    transport, _ = serve_pages({None: page(["1"], "c2", "46-47°F"), "c2": page(["2"])})
    async with Http(CFG, transport=transport) as http:
        await gamma.list_markets(http, raw)
    lines = read_jsonl(raw)
    assert len(lines) == 2
    assert lines[0]["markets"][0]["groupItemTitle"] == "46-47°F"
    assert [m["id"] for m in gamma.markets_from_raw(lines)] == ["1", "2"]


@pytest.mark.anyio
async def test_fetch_series_trims_and_saves(tmp_path):
    def handler(req):
        slug = req.url.params["slug"]
        if slug == "missing":
            return httpx.Response(200, json=[])
        return httpx.Response(
            200,
            json=[{"slug": slug, "title": "Chicago", "recurrence": "daily", "events": [{"id": 1}]}],
        )

    raw = tmp_path / "series.jsonl"
    async with Http(CFG, transport=httpx.MockTransport(handler)) as http:
        series, n_failed = await gamma.fetch_series(http, {"chicago-daily-weather", "missing"}, raw)
    assert series == {
        "chicago-daily-weather": {"slug": "chicago-daily-weather", "title": "Chicago", "recurrence": "daily"}
    }
    assert n_failed == 0
    saved = read_jsonl(raw)
    assert len(saved) == 1 and "events" not in saved[0]

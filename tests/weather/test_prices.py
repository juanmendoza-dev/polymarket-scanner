import json
from datetime import datetime, timezone

import httpx
import pytest

from conftest import load_fixture
from pmscan.http import Http
from pmscan.weather.events import parse_event
from pmscan.weather.prices import age_minutes, download_prices, load_price_times, load_prices, price_at
from test_http import CFG

LONDON = parse_event(load_fixture("weather/closed_events.json")[1], closed=True)
LONDON_ENTRY = datetime(2026, 4, 19, 17, tzinfo=timezone.utc)
HISTORY = load_fixture("weather/prices_london.json")


def test_later_price_ignored():
    """Leak test: a point after entry must never be the price."""
    entry = 1_000_000
    points = [{"t": entry - 3600, "p": 0.30}, {"t": entry + 3600, "p": 0.90}]
    assert price_at(points, entry) == 0.30


def test_price_at_is_last_point_at_or_before_entry():
    entry = 1_000_000
    points = [{"t": entry, "p": 0.41}, {"t": entry - 7200, "p": 0.20}, {"t": entry - 3600, "p": 0.35}]
    assert price_at(points, entry) == 0.41
    assert price_at([{"t": entry + 1, "p": 0.5}], entry) is None
    assert price_at([], entry) is None


def serve():
    calls = []

    def handler(req):
        calls.append(req)
        assert req.url.path == "/batch-prices-history"
        return httpx.Response(200, json=HISTORY)

    return httpx.MockTransport(handler), calls


@pytest.mark.anyio
async def test_download_then_load_offline(tmp_path):
    transport, calls = serve()
    async with Http(CFG, transport=transport) as http:
        await download_prices(http, tmp_path, [(LONDON, LONDON_ENTRY)])
        await download_prices(http, tmp_path, [(LONDON, LONDON_ENTRY)])
    assert len(calls) == 1
    body = json.loads(calls[0].content)
    entry_ts = int(LONDON_ENTRY.timestamp())
    assert body == {
        "markets": [b.yes_token for b in LONDON.buckets],
        "start_ts": entry_ts - 12 * 3600,
        "end_ts": entry_ts,
        "fidelity": 60,
    }
    mids = load_prices(tmp_path, LONDON, LONDON_ENTRY)
    assert len(mids) == len(LONDON.buckets)
    assert mids[[b.label for b in LONDON.buckets].index("13°C")] == 0.505
    assert sum(mids) == pytest.approx(1.007)


def test_load_prices_not_downloaded_is_none(tmp_path):
    assert load_prices(tmp_path, LONDON, LONDON_ENTRY) is None


@pytest.mark.anyio
async def test_bucket_without_history_is_none(tmp_path):
    first = LONDON.buckets[0].yes_token
    body = {"history": {k: v for k, v in HISTORY["history"].items() if k != first}}
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json=body))
    async with Http(CFG, transport=transport) as http:
        await download_prices(http, tmp_path, [(LONDON, LONDON_ENTRY)])
    mids = load_prices(tmp_path, LONDON, LONDON_ENTRY)
    assert mids[0] is None and mids[1] is not None


def test_price_times_line_up_with_prices_and_give_ages(tmp_path):
    entry_ts = int(LONDON_ENTRY.timestamp())
    first, second = LONDON.buckets[0].yes_token, LONDON.buckets[1].yes_token
    history = {first: [{"t": entry_ts - 7200, "p": 0.2}, {"t": entry_ts, "p": 0.3}, {"t": entry_ts + 60, "p": 0.9}],
               second: [{"t": entry_ts - 5400, "p": 0.4}]}
    path = tmp_path / "prices" / LONDON.series / f"{LONDON.target}.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"entry_ts": entry_ts, "history": history}), encoding="utf-8")
    times = load_price_times(tmp_path, LONDON, LONDON_ENTRY)
    mids = load_prices(tmp_path, LONDON, LONDON_ENTRY)
    assert times[:2] == [entry_ts, entry_ts - 5400] and mids[:2] == [0.3, 0.4]
    assert times[2:] == [None] * (len(LONDON.buckets) - 2)
    assert age_minutes(LONDON_ENTRY, times[0]) == 0  # a point exactly at entry is brand new
    assert age_minutes(LONDON_ENTRY, times[1]) == 90
    assert age_minutes(LONDON_ENTRY, None) is None
    assert load_price_times(tmp_path / "nothing", LONDON, LONDON_ENTRY) is None

import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Tests run on recorded fixtures only; any real HTTP request fails loudly."""

    async def blocked(self, request):
        raise RuntimeError(f"test tried to reach the network: {request.url}")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", blocked)


@pytest.fixture
def anyio_backend():
    return "asyncio"


def load_fixture(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


# before the fixture weather event's endDate (2026-12-08T12:00Z), so its buckets pass the prefilter
SCAN_NOW = datetime(2026, 12, 7, 18, 0, tzinfo=timezone.utc)


def mock_api(drop_books: set[str] = frozenset()) -> httpx.MockTransport:
    """Offline Gamma + CLOB serving the recorded fixtures."""
    markets = load_fixture("markets_page.json")["markets"] + load_fixture("weather_markets.json")
    series = load_fixture("series_chicago.json")
    books = {b["asset_id"]: b for b in load_fixture("books_weather.json")}

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path == "/markets/keyset":
            return httpx.Response(200, json={"markets": markets})
        if path == "/series":
            return httpx.Response(200, json=series if req.url.params["slug"] == series[0]["slug"] else [])
        if path == "/books":
            ids = [t["token_id"] for t in json.loads(req.content)]
            return httpx.Response(200, json=[books[i] for i in ids if i in books and i not in drop_books])
        return httpx.Response(404)

    return httpx.MockTransport(handler)

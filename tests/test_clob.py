import json

import httpx
import pytest

from pmscan import clob
from pmscan.http import ClobForbidden, Http
from pmscan.rawio import read_jsonl
from test_http import CFG


def book(asset_id):
    return {"asset_id": asset_id, "bids": [], "asks": [{"price": "0.5", "size": "10"}]}


def books_server(fail=lambda ids: None, only=None):
    """Returns books for requested ids (optionally a subset, reversed). fail(ids) -> status or None."""
    calls = []

    def handler(req):
        ids = [t["token_id"] for t in json.loads(req.content)]
        calls.append(ids)
        status = fail(ids)
        if status:
            return httpx.Response(status)
        served = [i for i in ids if only is None or i in only]
        return httpx.Response(200, json=[book(i) for i in reversed(served)])

    return httpx.MockTransport(handler), calls


@pytest.mark.anyio
async def test_keyed_by_asset_id_even_if_reordered_or_missing(tmp_path):
    transport, _ = books_server(only={"a", "c"})
    async with Http(CFG, transport=transport) as http:
        books, skipped = await clob.fetch_books(http, ["a", "b", "c"], 100, tmp_path / "b.jsonl")
    assert set(books) == {"a", "c"}
    assert books["c"]["asset_id"] == "c"
    assert skipped == 0
    assert clob.books_from_raw(read_jsonl(tmp_path / "b.jsonl")).keys() == {"a", "c"}


@pytest.mark.anyio
async def test_halves_batch_on_error_and_keeps_size(tmp_path):
    transport, calls = books_server(fail=lambda ids: 400 if len(ids) > 2 else None)
    tokens = list("abcdefgh")
    async with Http(CFG, transport=transport) as http:
        books, skipped = await clob.fetch_books(http, tokens, 4, tmp_path / "b.jsonl")
    assert set(books) == set(tokens)
    assert skipped == 0
    first_fail = next(i for i, c in enumerate(calls) if len(c) > 2)
    assert all(len(c) <= 2 for c in calls[first_fail + 1:])


@pytest.mark.anyio
async def test_skips_batch_when_halves_fail(tmp_path):
    transport, _ = books_server(fail=lambda ids: 500 if "bad" in ids else None)
    async with Http(CFG, transport=transport) as http:
        books, skipped = await clob.fetch_books(http, ["a", "b", "bad", "c"], 4, tmp_path / "b.jsonl")
    assert skipped == 2
    assert set(books) == {"a", "b"}


@pytest.mark.anyio
async def test_forbidden_propagates(tmp_path):
    transport, _ = books_server(fail=lambda ids: 403)
    async with Http(CFG, transport=transport) as http:
        with pytest.raises(ClobForbidden):
            await clob.fetch_books(http, ["a"], 4, tmp_path / "b.jsonl")

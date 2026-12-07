import asyncio
import logging
from pathlib import Path

from pmscan.http import GAMMA, Http, RequestFailed
from pmscan.rawio import append_jsonl

log = logging.getLogger(__name__)


def markets_from_raw(pages: list[dict]) -> list[dict]:
    seen: set[str] = set()
    markets = []
    for p in pages:
        for m in p.get("markets", []):
            if m.get("id") in seen:
                continue
            seen.add(m.get("id"))
            markets.append(m)
    return markets


async def list_markets(http: Http, raw_path: Path, limit_pages: int | None = None) -> list[dict]:
    pages = []
    cursor = None
    while limit_pages is None or len(pages) < limit_pages:
        # include_tag puts tags[] on each market; events[0] in the listing carries none
        params = {"limit": 100, "closed": "false", "include_tag": "true"}
        if cursor:
            params["after_cursor"] = cursor
        body = await http.get_json(GAMMA + "/markets/keyset", params=params)
        append_jsonl(raw_path, body)
        pages.append(body)
        cursor = body.get("next_cursor")
        if not cursor:
            break
    return markets_from_raw(pages)


async def fetch_series(http: Http, slugs: set[str], raw_path: Path) -> tuple[dict[str, dict], int]:
    """Fetch each series once; returns (series by slug, number of failed requests)."""

    async def one(slug):
        try:
            body = await http.get_json(GAMMA + "/series", params={"slug": slug})
        except RequestFailed as e:
            log.warning("series %s failed: %s", slug, e)
            return slug, None, True
        if isinstance(body, list):
            body = body[0] if body else None
        if not body:
            return slug, None, False
        return slug, {k: body.get(k) for k in ("slug", "title", "recurrence")}, False

    results = await asyncio.gather(*(one(s) for s in sorted(slugs)))
    series = {}
    n_failed = 0
    for slug, trimmed, failed in results:
        n_failed += failed
        if trimmed:
            series[slug] = trimmed
            append_jsonl(raw_path, trimmed)
    return series, n_failed

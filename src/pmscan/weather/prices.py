"""Hourly Yes-price history (a mid on live markets) around each entry, cached per city-day."""

import asyncio
import logging
from collections import Counter
from datetime import datetime
from pathlib import Path

from pmscan.http import CLOB, Http, RequestFailed
from pmscan.rawio import read_json, write_json_atomic
from pmscan.weather.events import CityDay

WINDOW_S = 12 * 3600  # fetch [entry - 12h, entry]
MAX_TOKENS = 20  # batch-prices-history limit
BATCH = 16

log = logging.getLogger(__name__)


def price_at(points: list[dict], entry_ts: int) -> float | None:
    """Last price at or before entry. Anything later is ignored, whatever the API returned."""
    before = [pt for pt in points if pt["t"] <= entry_ts]
    return max(before, key=lambda pt: pt["t"])["p"] if before else None


def _path(cache_dir: Path, cd: CityDay) -> Path:
    return cache_dir / "prices" / cd.series / f"{cd.target}.json"


async def _fetch(http: Http, tokens: list[str], entry_ts: int) -> dict[str, list]:
    history: dict[str, list] = {}
    for i in range(0, len(tokens), MAX_TOKENS):
        body = {"markets": tokens[i : i + MAX_TOKENS], "start_ts": entry_ts - WINDOW_S, "end_ts": entry_ts, "fidelity": 60}
        history.update((await http.post_json(CLOB + "/batch-prices-history", body)).get("history") or {})
    return history


async def download_prices(http: Http, cache_dir: Path, jobs: list[tuple[CityDay, datetime]]) -> dict:
    counts: Counter = Counter()

    async def job(cd: CityDay, entry: datetime):
        entry_ts = int(entry.timestamp())
        path = _path(cache_dir, cd)
        if path.exists() and read_json(path).get("entry_ts") == entry_ts:
            counts["cached"] += 1
            return
        try:
            history = await _fetch(http, [b.yes_token for b in cd.buckets], entry_ts)
        except RequestFailed as e:
            log.warning("prices %s failed: %s", cd.slug, e)
            counts["failed"] += 1
            return
        write_json_atomic(path, {"entry_ts": entry_ts, "history": history})
        counts["fetched"] += 1

    for i in range(0, len(jobs), BATCH):
        async with asyncio.TaskGroup() as tg:
            for cd, entry in jobs[i : i + BATCH]:
                tg.create_task(job(cd, entry))
        done = min(i + BATCH, len(jobs))
        if done // 1000 != i // 1000 or done == len(jobs):
            print(f"  prices: {done:,}/{len(jobs):,} city-days", flush=True)
    return dict(counts)


def load_prices(cache_dir: Path, cd: CityDay, entry: datetime) -> list[float | None] | None:
    """One price per bucket (None where the bucket has no point at or before entry); None if not downloaded."""
    path = _path(cache_dir, cd)
    if not path.exists():
        return None
    body = read_json(path)
    entry_ts = int(entry.timestamp())
    if body.get("entry_ts") != entry_ts:
        return None
    return [price_at(body["history"].get(b.yes_token, []), entry_ts) for b in cd.buckets]

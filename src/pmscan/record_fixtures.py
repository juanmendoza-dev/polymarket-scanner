"""Refresh tests/fixtures from the live API. Run on purpose only:

    uv run python -m pmscan.record_fixtures
"""

import asyncio
import copy
import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from pmscan.config import load_config
from pmscan.http import CLOB, GAMMA, Http

OUT = Path("tests/fixtures")
SERIES = "chicago-daily-weather"


def save(name: str, obj) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    print("wrote", OUT / name)


def first(body):
    return body[0] if isinstance(body, list) else body


async def main() -> None:
    cfg = load_config()
    async with Http(cfg["http"]) as http:
        page = await http.get_json(GAMMA + "/markets/keyset", params={"limit": 100, "closed": "false", "include_tag": "true"})
        save("markets_page.json", page)

        series = first(await http.get_json(GAMMA + "/series", params={"slug": SERIES}))
        now = datetime.now(timezone.utc).isoformat()
        upcoming = [e for e in series.get("events", []) if not e.get("closed") and e.get("endDate", "") > now]
        event_slug = min(upcoming, key=lambda e: e["endDate"])["slug"]
        trimmed = dict(series, events=series.get("events", [])[:3])
        save("series_chicago.json", [trimmed])

        event = first(await http.get_json(GAMMA + "/events", params={"slug": event_slug}))
        save("weather_event.json", event)

        markets = []
        for m in event["markets"]:
            listed = await http.get_json(GAMMA + "/markets", params={"slug": m["slug"], "include_tag": "true"})
            markets.append(first(listed))
        save("weather_markets.json", markets)

        # buckets priced nearest 50c have real two-sided books; tail buckets sit at 0.1c
        top = sorted(markets, key=lambda m: abs(float(json.loads(m["outcomePrices"])[0]) - 0.5))[:3]
        tokens = [t for m in top for t in json.loads(m["clobTokenIds"])]
        books = await http.post_json(CLOB + "/books", [{"token_id": t} for t in tokens])
        save("books_weather.json", books)

    source = next(b for b in books if b["bids"] and b["asks"])
    empty = copy.deepcopy(source)
    empty["bids"] = []
    empty["_derived"] = f"real book {source['asset_id']} with bids removed"
    save("book_empty_bids.json", empty)

    thin = copy.deepcopy(source)
    best = min(thin["asks"], key=lambda lv: Decimal(lv["price"]))
    thin["asks"] = [{"price": best["price"], "size": str(min(Decimal(best["size"]), Decimal(50)))}]
    thin["_derived"] = f"real book {source['asset_id']} with asks cut to best level, size capped at 50"
    save("book_thin.json", thin)


if __name__ == "__main__":
    asyncio.run(main())

"""Category + reference-source tagging. Rules are ordered most specific first; first match wins."""

import re
from collections import Counter
from collections.abc import Callable, Iterable

from pmscan.parse import MarketRow

SHORT_TERM = re.compile(r"\d{1,2}(:\d{2})?\s*[ap]m\s*-\s*\d{1,2}(:\d{2})?\s*[ap]m", re.I)


def _tags(r: MarketRow) -> set[str]:
    return {t.lower() for t in r.tags}


def _text(r: MarketRow) -> str:
    return f"{r.event_title or ''} {r.question or ''}".lower()


def _has(*slugs: str) -> Callable[[MarketRow], bool]:
    wanted = set(slugs)
    return lambda r: bool(_tags(r) & wanted)


def _daily_temp(r: MarketRow) -> bool:
    titles = ((r.event_title or "").lower(), (r.question or "").lower())
    return (r.series_slug or "").endswith("-daily-weather") or any(
        t.startswith("highest temperature in") for t in titles
    )


def _crypto_short(r: MarketRow) -> bool:
    text = _text(r)
    return "up or down" in text and bool(SHORT_TERM.search(text))


RULES: list[tuple[str, Callable[[MarketRow], bool]]] = [
    ("weather-daily-temp", _daily_temp),
    ("weather-other", _has("weather", "climate")),
    ("sports-soccer", _has("soccer", "epl", "la-liga", "ucl", "mls", "serie-a", "bundesliga", "ligue-1", "uel")),
    ("sports-other", _has("sports", "nba", "nfl", "mlb", "nhl", "tennis", "mma", "ufc", "esports", "golf", "cricket", "f1", "boxing", "ncaa", "cfb", "ncaaf", "ncaa-football", "football", "basketball", "hockey")),
    ("crypto-shortterm", _crypto_short),
    ("crypto", _has("crypto", "bitcoin", "ethereum", "solana")),
    ("economics", _has("economy", "fed", "cpi", "jobs", "inflation", "rates")),
    ("finance", _has("stocks", "finance", "earnings", "ipo", "ipos")),
    ("mentions", _has("mentions")),
    ("politics-elections", _has("elections")),
    ("politics", _has("politics")),
    ("geopolitics", _has("geopolitics", "world")),
    ("culture", _has("culture", "pop-culture", "movies", "music", "awards")),
    ("tech", _has("tech", "ai")),
]

REFERENCE = {
    "weather-daily-temp": "nws/ecmwf forecasts + METAR station",
    "sports-soccer": "sharp sportsbook odds (Pinnacle)",
    "sports-other": "sharp sportsbook odds (Pinnacle)",
    "crypto": "exchange spot/options prices",
    "crypto-shortterm": "exchange spot/options prices",
    "economics": "Kalshi / consensus forecasts / CME FedWatch",
    "finance": "market prices / options",
}


def categorize(row: MarketRow) -> str:
    return next((name for name, match in RULES if match(row)), "other")


def reference_source(category: str) -> str:
    return REFERENCE.get(category, "none")


def kalshi_hint(category: str) -> bool:
    return category == "economics" or category.startswith(("weather-", "politics"))


def station(row: MarketRow) -> str | None:
    m = re.search(r"ids=([A-Z]{4})", row.resolution_source or "")
    if m:
        return m.group(1)
    m = re.search(r"\(([A-Z]{4})\)", row.description or "")
    return m.group(1) if m else None


def top_tags(rows: Iterable[MarketRow], n: int = 50) -> list[tuple[str, int]]:
    return Counter(t.lower() for r in rows for t in r.tags).most_common(n)

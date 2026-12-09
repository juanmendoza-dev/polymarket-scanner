"""Gamma daily-high-temperature events: download (cached), parse into CityDay records, clean."""

import json
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from pmscan.http import GAMMA, Http
from pmscan.rawio import read_json, write_json_atomic

REQUESTED = "_series_requested"  # added in memory by download_events; cached files are left as fetched
STATION_RE = re.compile(r"(?:ids=|site=|wunderground\.com/history/daily/\S*?/)([A-Za-z]{4})\b")

_NUM = r"(-?\d+)"
_RANGE = re.compile(rf"^{_NUM}\s*-\s*{_NUM}\s*°\s*([FC])$")
_SINGLE = re.compile(rf"^{_NUM}\s*°\s*([FC])$")
_BELOW = re.compile(rf"^{_NUM}\s*°\s*([FC]) or below$")
_HIGHER = re.compile(rf"^{_NUM}\s*°\s*([FC]) or higher$")


class Skip(Exception):
    """A city-day that can't be used; args[0] is the reason counted in the funnel."""


@dataclass(frozen=True)
class Bucket:
    label: str
    lo: float  # inclusive edge of the unrounded temperature, in `unit`
    hi: float  # exclusive edge
    unit: str  # "F" or "C"
    yes_token: str
    won: bool | None


@dataclass(frozen=True)
class CityDay:
    series: str
    slug: str
    target: date
    station: str | None
    buckets: tuple[Bucket, ...]
    resolved_at: datetime | None
    fee_rate: float | None
    source: str | None = None  # how it resolves: metar / wunderground / nws-cli / other (resolution_source)


def parse_label(label: str) -> tuple[float, float, str]:
    """Whole-degree bucket label -> [lo, hi) of the unrounded value (the market rounds to whole degrees)."""
    s = (label or "").strip().replace("–", "-").replace("−", "-")
    if m := _RANGE.match(s):
        return int(m[1]) - 0.5, int(m[2]) + 0.5, m[3]
    if m := _SINGLE.match(s):
        return int(m[1]) - 0.5, int(m[1]) + 0.5, m[2]
    if m := _BELOW.match(s):
        return -math.inf, int(m[1]) + 0.5, m[2]
    if m := _HIGHER.match(s):
        return int(m[1]) - 0.5, math.inf, m[2]
    raise Skip("bad label")


def station_from_text(text: str) -> str | None:
    m = STATION_RE.search(text or "")
    return m[1].upper() if m else None


def _ts(value) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def _bucket(m: dict, closed: bool) -> Bucket:
    lo, hi, unit = parse_label(m.get("groupItemTitle"))
    try:
        outcomes = json.loads(m["outcomes"])
        yes = outcomes.index("Yes")
        token = json.loads(m["clobTokenIds"])[yes]
    except (KeyError, ValueError, IndexError, TypeError):
        raise Skip("bad outcomes")
    won = None
    if closed:
        p = float(json.loads(m.get("outcomePrices") or "[]")[yes]) if m.get("outcomePrices") else None
        if p not in (0.0, 1.0):
            raise Skip("no single winner")
        won = p == 1.0
    return Bucket(m["groupItemTitle"], lo, hi, unit, str(token), won)


def event_series(raw: dict) -> str | None:
    """The series slug that was asked for (set by download_events), else the payload's own."""
    return raw.get(REQUESTED) or raw.get("seriesSlug")


def _sources(raw: dict) -> list[dict]:
    return [raw, *(raw.get("markets") or [])]


def event_text(raw: dict) -> str:
    """Resolution source and description of the event and its markets."""
    return " ".join(f"{src.get('resolutionSource') or ''} {src.get('description') or ''}" for src in _sources(raw))


def event_station(raw: dict) -> str | None:
    """First station code found, looking at the event, then each market."""
    for src in _sources(raw):
        station = station_from_text(f"{src.get('resolutionSource') or ''} {src.get('description') or ''}")
        if station:
            return station
    return None


SOURCES = (
    ("nws-cli", ("product=cli", "climatological report")),
    ("metar", ("aviationweather.gov", "metar")),
    ("wunderground", ("wunderground.com",)),
)


def resolution_source(raw: dict) -> str:
    """metar / wunderground / nws-cli / other. The resolution source URLs decide; the description only if they
    say nothing. NWS CLI reports use local standard time all year, so their day differs from ours during DST."""
    urls = " ".join(src.get("resolutionSource") or "" for src in _sources(raw)).lower()
    text = event_text(raw).lower()
    for haystack in (urls, text):
        for name, needles in SOURCES:
            if any(n in haystack for n in needles):
                return name
    return "other"


def station_table(raws: list[dict], start: date) -> list[dict]:
    """Per series and station: first and last target date, how many events, and how many of those don't show the
    code as an upper-case word anywhere in their text (a regex misparse like /daily/pe/lima/SPJC -> LIMA)."""
    rows: dict[tuple, dict] = {}
    for raw in raws:
        day = raw.get("eventDate")
        if not day or day < start.isoformat():
            continue
        code = event_station(raw)
        key = (event_series(raw) or "", code or "")
        r = rows.setdefault(key, {"series": key[0], "station": code, "first": day, "last": day, "events": 0, "flagged": 0})
        r["first"], r["last"] = min(r["first"], day), max(r["last"], day)
        r["events"] += 1
        r["flagged"] += bool(code) and not re.search(rf"\b{code}\b", event_text(raw))
    return [rows[k] for k in sorted(rows)]


def parse_event(raw: dict, closed: bool) -> CityDay:
    if not raw.get("eventDate"):
        raise Skip("no target date")
    markets = raw.get("markets") or []
    buckets = sorted((_bucket(m, closed) for m in markets), key=lambda b: b.lo)
    contiguous = (
        buckets
        and buckets[0].lo == -math.inf
        and buckets[-1].hi == math.inf
        and all(a.hi == b.lo for a, b in zip(buckets, buckets[1:]))
        and len({b.unit for b in buckets}) == 1
    )
    if not contiguous:
        raise Skip("buckets not contiguous")
    if closed and sum(b.won for b in buckets) != 1:
        raise Skip("no single winner")

    station = event_station(raw)
    closed_times = [t for t in (_ts(x.get("closedTime")) for x in [raw, *markets]) if t]
    schedule = (markets[0].get("feeSchedule") or {}) if markets else {}
    fee_rate = schedule.get("rate")
    if fee_rate is None and markets and markets[0].get("feesEnabled") is False:
        fee_rate = 0.0
    return CityDay(
        series=event_series(raw),
        slug=raw["slug"],
        target=date.fromisoformat(raw["eventDate"]),
        station=station,
        buckets=tuple(buckets),
        resolved_at=max(closed_times) if closed and closed_times else None,
        fee_rate=None if fee_rate is None else float(fee_rate),
        source=resolution_source(raw),
    )


def clean(raws: list[dict], start: date, closed: bool) -> tuple[list[CityDay], Counter]:
    """Parse events on/after `start`, drop repeats of the same event id, drop arch- twins, skip still-ambiguous
    duplicates. Returns (days, skip counts)."""
    skips: Counter = Counter()
    groups: dict[tuple, list[CityDay]] = defaultdict(list)
    seen_ids = set()
    for raw in raws:
        hint = raw.get("eventDate") or (raw.get("endDate") or "")[:10]
        if not hint or hint < start.isoformat():
            skips["before start"] += 1
            continue
        if raw.get("id") is not None:
            if raw["id"] in seen_ids:  # the same event twice (paging shifted); keep the first
                skips["duplicate id"] += 1
                continue
            seen_ids.add(raw["id"])
        try:
            cd = parse_event(raw, closed)
        except Skip as e:
            skips[e.args[0]] += 1
            continue
        groups[(cd.series, cd.target)].append(cd)

    days = []
    for group in groups.values():
        if len(group) == 1:
            days.append(group[0])
            continue
        real = [d for d in group if not d.slug.startswith("arch-")]
        if len(real) == 1:
            days.append(real[0])
            skips["arch twin"] += len(group) - 1
        else:
            skips["duplicate city-day"] += len(group)
    return sorted(days, key=lambda d: (d.series, d.target)), skips


async def download_events(http: Http, series: list[str], cache_dir: Path, closed: bool, refresh: bool) -> list[dict]:
    """All events of each series, each tagged with the series slug asked for. Closed events are cached per
    series (as fetched, untagged); open ones always fetched fresh."""
    out = []
    for slug in series:
        path = cache_dir / "events" / "closed" / f"{slug}.json"
        if closed and path.exists() and not refresh:
            out.extend({**e, REQUESTED: slug} for e in read_json(path))
            continue
        events, offset = [], 0
        while True:
            params = {"series_slug": slug, "closed": str(closed).lower(), "limit": 100, "offset": offset}
            page = await http.get_json(GAMMA + "/events", params=params)
            events.extend(page)
            if len(page) < 100:
                break
            offset += 100
        if closed:
            write_json_atomic(path, events)
        out.extend({**e, REQUESTED: slug} for e in events)
    return out

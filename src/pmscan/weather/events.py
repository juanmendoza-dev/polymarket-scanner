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

    station = None
    for src in [raw, *markets]:
        station = station_from_text(f"{src.get('resolutionSource') or ''} {src.get('description') or ''}")
        if station:
            break

    closed_times = [t for t in (_ts(x.get("closedTime")) for x in [raw, *markets]) if t]
    schedule = (markets[0].get("feeSchedule") or {}) if markets else {}
    fee_rate = schedule.get("rate")
    if fee_rate is None and markets and markets[0].get("feesEnabled") is False:
        fee_rate = 0.0
    return CityDay(
        series=raw.get("seriesSlug"),
        slug=raw["slug"],
        target=date.fromisoformat(raw["eventDate"]),
        station=station,
        buckets=tuple(buckets),
        resolved_at=max(closed_times) if closed and closed_times else None,
        fee_rate=None if fee_rate is None else float(fee_rate),
    )


def clean(raws: list[dict], start: date, closed: bool) -> tuple[list[CityDay], Counter]:
    """Parse events on/after `start`, drop arch- twins, skip still-ambiguous duplicates. Returns (days, skip counts)."""
    skips: Counter = Counter()
    groups: dict[tuple, list[CityDay]] = defaultdict(list)
    for raw in raws:
        hint = raw.get("eventDate") or (raw.get("endDate") or "")[:10]
        if not hint or hint < start.isoformat():
            skips["before start"] += 1
            continue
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
    """All events of each series. Closed events are cached per series; open ones always fetched fresh."""
    out = []
    for slug in series:
        path = cache_dir / "events" / "closed" / f"{slug}.json"
        if closed and path.exists() and not refresh:
            out.extend(read_json(path))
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
        out.extend(events)
    return out

"""ECMWF IFS 0.25 single runs from Open-Meteo: which run the rule may use, the daily high, a resumable cache.

Only runs that started at least RUN_LEAD_HOURS before entry are ever looked at, in the cache or online.
Times are requested in GMT and converted locally: Open-Meteo's timezone=auto applies today's UTC offset
to past dates, which is wrong across DST changes.
"""

import asyncio
import logging
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

from pmscan.http import Http, RequestFailed
from pmscan.rawio import read_json, write_json_atomic
from pmscan.weather.rule import ENTRY_HOUR, RUN_LEAD_HOURS
from pmscan.weather.stations import Station

SINGLE_RUNS = "https://single-runs-api.open-meteo.com/v1/forecast"
MODEL = "ecmwf_ifs025"
RUN_STEP = timedelta(hours=6)
FALLBACK_RUNS = 2  # if a run is missing, try the one 6h and then 12h earlier, never later
FRESH = timedelta(hours=24)  # a run younger than this may just be unpublished; don't cache it as missing

log = logging.getLogger(__name__)
UTC = timezone.utc


class QuotaExhausted(Exception):
    pass


class _BudgetReached(Exception):
    pass


def entry_time(target: date, tz: str) -> datetime:
    local = datetime.combine(target - timedelta(days=1), time(ENTRY_HOUR), tzinfo=ZoneInfo(tz))
    return local.astimezone(UTC)


def candidate_runs(entry: datetime) -> list[datetime]:
    latest = entry - timedelta(hours=RUN_LEAD_HOURS)
    first = latest.replace(hour=latest.hour - latest.hour % 6, minute=0, second=0, microsecond=0)
    return [first - i * RUN_STEP for i in range(FALLBACK_RUNS + 1)]


def run_path(cache_dir: Path, station: str, run: datetime) -> Path:
    return cache_dir / "forecasts" / station / f"{run:%Y-%m-%dT%H}.json"


def daily_high(fc: dict, target: date, tz: str) -> float | None:
    """Max hourly temperature over the local target day; None unless every hour of that day is present."""
    zone = ZoneInfo(tz)
    start = datetime.combine(target, time(0), tzinfo=zone).astimezone(UTC)
    end = datetime.combine(target + timedelta(days=1), time(0), tzinfo=zone).astimezone(UTC)
    hours = int((end - start) / timedelta(hours=1))
    values = [
        v
        for t, v in zip(fc["time"], fc["temperature_2m"])
        if start <= datetime.fromisoformat(t).replace(tzinfo=UTC) < end
    ]
    if len(values) != hours or any(v is None for v in values):
        return None
    return max(values)


def _lookup(cache_dir: Path, station: str, entry: datetime) -> tuple[str, datetime | None, dict | None]:
    for run in candidate_runs(entry):
        path = run_path(cache_dir, station, run)
        if not path.exists():
            return "not downloaded", None, None
        body = read_json(path)
        if "unavailable" not in body:
            return "ok", run, body
    return "unavailable at source", None, None


def load_forecast(cache_dir: Path, station: str, entry: datetime) -> tuple[datetime, dict] | None:
    """Offline: the first allowed run that is cached with data. None if a needed run isn't downloaded."""
    status, run, body = _lookup(cache_dir, station, entry)
    return (run, body) if status == "ok" else None


def forecast_status(cache_dir: Path, station: str, entry: datetime) -> str:
    """Why load_forecast did or didn't find a run: "ok", "not downloaded" (a run it needed to look at isn't in
    the cache) or "unavailable at source" (all allowed runs are cached as missing at Open-Meteo)."""
    return _lookup(cache_dir, station, entry)[0]


async def _fetch(http: Http, st: Station, run: datetime) -> dict:
    params = {
        "latitude": st.lat,
        "longitude": st.lon,
        "hourly": "temperature_2m",
        "models": MODEL,
        "run": f"{run:%Y-%m-%dT%H:%M}",
        "timezone": "GMT",
        "forecast_days": 4,
    }
    try:
        body = await http.get_json(SINGLE_RUNS, params=params)
    except RequestFailed as e:
        if e.status == 400 and "not available" in (e.body or ""):
            return {"unavailable": e.body}
        raise
    offset, unit = body.get("utc_offset_seconds"), (body.get("hourly_units") or {}).get("temperature_2m")
    if offset != 0 or unit != "°C":  # daily_high reads the times as GMT and the values as °C
        raise RequestFailed(f"open-meteo reply for {st.code} run {run:%Y-%m-%dT%H} isn't GMT and °C "
                            f"(utc_offset_seconds={offset!r}, temperature_2m unit={unit!r})")
    return {"time": body["hourly"]["time"], "temperature_2m": body["hourly"]["temperature_2m"]}


async def ensure_forecast(
    http: Http,
    cache_dir: Path,
    st: Station,
    entry: datetime,
    now: datetime,
    before_fetch: Callable[[], None] | None = None,
) -> tuple[datetime, dict] | None:
    """Like load_forecast, but downloads allowed runs that aren't cached yet."""
    for run in candidate_runs(entry):
        path = run_path(cache_dir, st.code, run)
        if path.exists():
            body = read_json(path)
        else:
            if before_fetch:
                before_fetch()
            body = await _fetch(http, st, run)
            if "unavailable" not in body or run < now - FRESH:
                write_json_atomic(path, body)
        if "unavailable" not in body:
            return run, body
    return None


async def ensure_with_waits(
    http: Http,
    cache_dir: Path,
    st: Station,
    entry: datetime,
    now: datetime,
    before_fetch: Callable[[], None] | None = None,
) -> tuple[datetime, dict] | None:
    """ensure_forecast that sits out Open-Meteo's minute/hour/concurrency 429s and raises QuotaExhausted on the
    daily one."""
    while True:
        try:
            return await ensure_forecast(http, cache_dir, st, entry, now, before_fetch)
        except RequestFailed as e:
            if e.status != 429:
                raise
            reason = (e.body or "").lower()
            if "daily" in reason:
                raise QuotaExhausted(e.body)
            wait = 600 if "hourly" in reason else 65
            print(f"  open-meteo said wait ({e.body}); waiting {wait}s", flush=True)
            await asyncio.sleep(wait)


async def download_forecasts(
    http: Http, cache_dir: Path, jobs: list[tuple[Station, datetime]], now: datetime, max_calls: int | None
) -> dict:
    """Make sure every (station, entry) has its run cached, oldest first, one request at a time (Open-Meteo
    answers 429 "Too many concurrent requests" otherwise). Raises QuotaExhausted on the daily limit;
    everything fetched so far stays cached, so a rerun resumes."""
    counts: Counter = Counter()
    jobs = sorted(jobs, key=lambda j: j[1])

    def before_fetch():
        if max_calls is not None and counts["fetched"] >= max_calls:
            raise _BudgetReached
        counts["fetched"] += 1

    for i, (st, entry) in enumerate(jobs, 1):
        try:
            got = await ensure_with_waits(http, cache_dir, st, entry, now, before_fetch)
        except _BudgetReached:
            return {**counts, "fetched": counts["fetched"], "stopped_at_budget": True}
        except QuotaExhausted as e:
            raise QuotaExhausted(f"{e} ({counts['fetched']:,} calls made this run)")
        except RequestFailed as e:
            log.warning("forecast %s %s failed: %s", st.code, entry, e)
            counts["failed"] += 1
        else:
            counts["ok" if got else "no run available"] += 1
        if i % 500 == 0 or i == len(jobs):
            print(f"  forecasts: {i:,}/{len(jobs):,} city-days, {counts['fetched']:,} calls", flush=True)
    return {**counts, "fetched": counts["fetched"], "stopped_at_budget": False}

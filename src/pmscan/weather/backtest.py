"""Turn cached events, forecasts and prices into hindsight-safe city-days, then apply the frozen rule.

What a city-day may use: the forecast run picked by candidate_runs (started 8h+ before entry), prices at or
before entry, and the forecasts + winners of days in the same series and station resolved before entry.
A city-day whose market had already closed at entry is skipped: an 18:00 trader couldn't have bet it.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from pmscan.weather.events import CityDay
from pmscan.weather.forecasts import daily_high, entry_time, forecast_status, load_forecast
from pmscan.weather.model import bucket_probs, fit, to_c
from pmscan.weather.prices import load_prices
from pmscan.weather.rule import MIN_PAST_DAYS, choose, cost_per_share, settle, sum_ok
from pmscan.weather.stations import Station

UTC = timezone.utc


@dataclass(frozen=True)
class Day:
    cd: CityDay
    station: Station
    entry: datetime
    run: datetime
    high_c: float
    mids: list[float | None] | None


@dataclass(frozen=True)
class Scored:
    day: Day
    probs: list[float]
    bias: float
    sigma: float
    n_past: int


def _day_end(cd: CityDay, tz: str) -> datetime:
    """Local midnight after the target day. The old "closed before day ended" filter compared resolved_at with
    this; it was dropped because it selected on the outcome (see the 2026-12 amendment in the plan). Kept for
    datacheck, which counts what that filter used to drop."""
    return datetime.combine(cd.target + timedelta(days=1), time(0), tzinfo=ZoneInfo(tz)).astimezone(UTC)


def assemble(city_days: list[CityDay], stations: dict[str, Station], cache_dir: Path) -> tuple[list[Day], Counter]:
    days, skips = [], Counter()
    for cd in city_days:
        if not cd.station:
            skips["no station"] += 1
            continue
        st = stations.get(cd.station)
        if st is None:
            skips["station not found"] += 1
            continue
        entry = entry_time(cd.target, st.tz)
        if cd.resolved_at is not None and cd.resolved_at <= entry:
            skips["closed at or before entry"] += 1
            continue
        got = load_forecast(cache_dir, st.code, entry)
        if got is None:
            status = forecast_status(cache_dir, st.code, entry)
            skips["forecast not downloaded" if status == "not downloaded" else "no run at source"] += 1
            continue
        run, fc = got
        high = daily_high(fc, cd.target, st.tz)
        if high is None:
            skips["forecast incomplete"] += 1
            continue
        days.append(Day(cd, st, entry, run, high, load_prices(cache_dir, cd, entry)))
    return days, skips


def _winner_c(cd: CityDay) -> tuple[float, float]:
    b = next(b for b in cd.buckets if b.won)
    return to_c(b.lo, b.unit), to_c(b.hi, b.unit)


def fit_days(past: list[Day]) -> tuple[float, float]:
    return fit([(p.high_c, *_winner_c(p.cd)) for p in past])


def score_days(days: list[Day]) -> tuple[list[Scored], Counter]:
    """Model probabilities for every city-day that has 30+ resolved past days and usable prices."""
    groups: dict[tuple, list[Day]] = defaultdict(list)
    for d in days:
        groups[(d.cd.series, d.station.code)].append(d)

    scored, skips = [], Counter()
    for d in sorted(days, key=lambda d: d.entry):
        past = [
            p
            for p in groups[(d.cd.series, d.station.code)]
            if p.cd.resolved_at is not None and p.cd.resolved_at < d.entry
        ]
        if len(past) < MIN_PAST_DAYS:
            skips["warm-up"] += 1
            continue
        if d.mids is None:
            skips["prices not downloaded"] += 1
            continue
        if None in d.mids:
            skips["no price at entry"] += 1
            continue
        if not sum_ok(d.mids):
            skips["price sum off"] += 1
            continue
        bias, sigma = fit_days(past)
        scored.append(Scored(d, bucket_probs(d.high_c + bias, sigma, d.cd.buckets), bias, sigma, len(past)))
    return scored, skips


def place_bets(scored: list[Scored], added: float) -> list[dict]:
    bets = []
    for s in scored:
        d = s.day
        i = choose(s.probs, d.mids, added)
        if i is None:
            continue
        cost = cost_per_share(d.mids[i], added)
        won = bool(d.cd.buckets[i].won)
        bets.append(
            {
                "series": d.cd.series,
                "station": d.station.code,
                "slug": d.cd.slug,
                "target": d.cd.target,
                "entry": d.entry,
                "run": d.run,
                "high_c": d.high_c,
                "bias": s.bias,
                "sigma": s.sigma,
                "n_past": s.n_past,
                "bucket": d.cd.buckets[i].label,
                "prob": s.probs[i],
                "mid": d.mids[i],
                "cost": cost,
                "edge": s.probs[i] - cost,
                "won": won,
                "profit": settle(cost, won),
            }
        )
    return bets


def coverage_by_month(city_days: list[CityDay], days: list[Day]) -> list[dict]:
    """Per target month: city-days, how many got a forecast high, and how many have every bucket priced at entry."""
    rows: dict[str, dict] = defaultdict(lambda: {"city_days": 0, "forecast_ok": 0, "prices_ok": 0})
    for cd in city_days:
        rows[str(cd.target)[:7]]["city_days"] += 1
    for d in days:
        r = rows[str(d.cd.target)[:7]]
        r["forecast_ok"] += 1
        r["prices_ok"] += d.mids is not None and None not in d.mids
    return [{"month": m, **rows[m]} for m in sorted(rows)]


def brier_rows(scored: list[Scored]) -> list[dict]:
    """One row per bucket: our probability, the market's (mids scaled to sum to 1), and the outcome."""
    rows = []
    for s in scored:
        total = sum(s.day.mids)
        for b, p, m in zip(s.day.cd.buckets, s.probs, s.day.mids):
            rows.append(
                {"slug": s.day.cd.slug, "target": s.day.cd.target, "series": s.day.cd.series, "bucket": b.label,
                 "prob": p, "market": m / total, "won": bool(b.won)}
            )
    return rows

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
from pmscan.weather.engines import EcmwfOpenMeteo, Engine, engine_high
from pmscan.weather.forecasts import candidate_runs, entry_time
from pmscan.weather.model import bucket_probs, fit, fit_info, to_c
from pmscan.weather.prices import age_minutes, load_price_points
from pmscan.weather.rule import MIN_PAST_DAYS, choose, cost_per_share, settle, sum_ok
from pmscan.weather.stations import Station

UTC = timezone.utc
IFS_CYCLE_CHANGE = datetime(2026, 5, 12, 6, tzinfo=UTC)  # Open-Meteo: runs from here use IFS cycle 50R1


@dataclass(frozen=True)
class Day:
    cd: CityDay
    station: Station
    entry: datetime
    run: datetime
    high_c: float
    mids: list[float | None] | None
    price_ts: tuple[int | None, ...] | None = None  # when each mid was recorded (unix seconds)
    engine: str = "ecmwf_ifs025"  # which forecast engine gave high_c


@dataclass(frozen=True)
class Scored:
    day: Day
    probs: list[float]
    bias: float
    sigma: float
    n_past: int
    converged: bool = True  # the optimizer's own success flag
    at_bound: bool = False  # bias or sigma ended on a bound (sigma at its 0.5 °C floor counts)


def _day_end(cd: CityDay, tz: str) -> datetime:
    """Local midnight after the target day. The old "closed before day ended" filter compared resolved_at with
    this; it was dropped because it selected on the outcome (see the 2026-12 amendment in the plan). Kept for
    datacheck, which counts what that filter used to drop."""
    return datetime.combine(cd.target + timedelta(days=1), time(0), tzinfo=ZoneInfo(tz)).astimezone(UTC)


def assemble(city_days: list[CityDay], stations: dict[str, Station], cache_dir: Path,
             engine: Engine | None = None) -> tuple[list[Day], Counter]:
    """City-days with a forecast high from `engine` (default: the rule's ECMWF runs) and prices at entry."""
    engine = engine or EcmwfOpenMeteo(cache_dir)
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
        got = engine_high(engine, st, cd.target, entry)
        if got is None:
            status = engine.status(st, entry)
            skips["forecast not downloaded" if status == "not downloaded" else "no run at source"] += 1
            continue
        fc, high = got
        if high is None:
            skips["forecast incomplete"] += 1
            continue
        points = load_price_points(cache_dir, cd, entry)
        mids = None if points is None else [pt["p"] if pt else None for pt in points]
        ts = None if points is None else tuple(pt["t"] if pt else None for pt in points)
        days.append(Day(cd, st, entry, fc.run, high, mids, ts, engine.name))
    return days, skips


def common_days(by_engine: dict[str, list[Day]]) -> dict[str, list[Day]]:
    """Keep only the city-days every engine has. Call it before score_days: the fit history and warm-up come from
    the same list, so an engine with more days would otherwise leave warm-up sooner and fit on more history."""
    if not by_engine:
        return {}
    common = set.intersection(*({d.cd.slug for d in days} for days in by_engine.values()))
    return {name: [d for d in days if d.cd.slug in common] for name, days in by_engine.items()}


def _winner_c(cd: CityDay) -> tuple[float, float]:
    b = next(b for b in cd.buckets if b.won)
    return to_c(b.lo, b.unit), to_c(b.hi, b.unit)


def fit_days(past: list[Day]) -> tuple[float, float]:
    return fit([(p.high_c, *_winner_c(p.cd)) for p in past])


def fit_days_info(past: list[Day]) -> tuple[float, float, bool, bool]:
    return fit_info([(p.high_c, *_winner_c(p.cd)) for p in past])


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
        bias, sigma, converged, at_bound = fit_days_info(past)
        probs = bucket_probs(d.high_c + bias, sigma, d.cd.buckets)
        scored.append(Scored(d, probs, bias, sigma, len(past), converged, at_bound))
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
                "price_age_min": _age(d, i),
                "max_price_age_min": _max_age(d),
                "fit_ok": s.converged and not s.at_bound,
                "engine": d.engine,
                **tags(d),
            }
        )
    return bets


def tags(d: Day) -> dict:
    """Grouping keys for the diagnostics: which run was used, unit, resolution source, IFS cycle."""
    behind = int((candidate_runs(d.entry)[0] - d.run) / timedelta(hours=6))
    return {
        "run_used": "primary" if behind == 0 else f"-{6 * behind}h",
        "unit": d.cd.buckets[0].unit,
        "source": d.cd.source or "unknown",
        "cycle": "from 2026-05-12 06Z" if d.run >= IFS_CYCLE_CHANGE else "before 2026-05-12 06Z",
    }


def _age(d: Day, i: int) -> float | None:
    return age_minutes(d.entry, d.price_ts[i]) if d.price_ts else None


def _max_age(d: Day) -> float | None:
    ages = [a for a in (_age(d, j) for j in range(len(d.mids))) if a is not None]
    return max(ages) if ages else None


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
        day_tags = tags(s.day)
        for i, (b, p, m) in enumerate(zip(s.day.cd.buckets, s.probs, s.day.mids)):
            rows.append(
                {"slug": s.day.cd.slug, "target": s.day.cd.target, "series": s.day.cd.series, "bucket": b.label,
                 "prob": p, "market": m / total, "won": bool(b.won), "mid": m, "price_age_min": _age(s.day, i),
                 "n_past": s.n_past, **day_tags}
            )
    return rows

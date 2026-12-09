"""`pmscan check` and `pmscan score`: the frozen rule against live order books, logged as paper picks."""

import csv
import os
from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from pmscan.clob import fetch_books
from pmscan.http import GAMMA, Http
from pmscan.rawio import append_jsonl
from pmscan.metrics import best_ask, best_bid, fillable_usd, levels, taker_fee_per_share
from pmscan.weather.backtest import assemble, fit_days
from pmscan.weather.events import CityDay, Skip, clean, download_events, parse_event
from pmscan.weather.forecasts import daily_high, ensure_with_waits, entry_time
from pmscan.weather.model import bucket_probs
from pmscan.weather.rule import FEE_RATE, MIN_PAST_DAYS, STAKE, choose, cost_per_share, settle, sum_ok
from pmscan.weather.stations import load_stations

COLUMNS = [
    "logged_at", "slug", "series", "station", "target", "run", "high_c", "bias", "sigma", "n_past", "bucket",
    "prob", "ask", "fee", "cost", "edge", "fillable_usd", "stake", "comparable", "minutes_from_entry",
    "result", "profit", "scored_at",
]
COMPARABLE_MINUTES = 60  # within this of 18:00 local the pick matches the backtest's entry time
MODEL_META = "https://api.open-meteo.com/data/ecmwf_ifs025/static/meta.json"
META_FIELDS = ("last_run_initialisation_time", "last_run_availability_time")
SLIPPAGE_CENTS = Decimal(2)


def _book_side(book: dict | None) -> tuple[float | None, float | None, float | None]:
    """(mid, best ask, $ fillable within 2c of the ask) from one Yes book.

    No bids counts as a bid of 0, like Polymarket's own midpoint and price history (checked 2026-12-08)."""
    if not book:
        return None, None, None
    bids, asks = levels(book.get("bids")), levels(book.get("asks"))
    bb, ba = best_bid(bids) or Decimal(0), best_ask(asks)
    if ba is None:
        return None, None, None
    return float((bb + ba) / 2), float(ba), float(fillable_usd(asks, SLIPPAGE_CENTS))


async def log_run_availability(http: Http, cache: Path, now: datetime) -> None:
    """One metadata request: when Open-Meteo's newest ECMWF run started and when it became available. Over many
    checks this gives the real lag behind RUN_LEAD_HOURS = 8. Appends to checks/run_availability.jsonl and never
    stops the check."""
    try:
        meta = await http.get_json(MODEL_META)
        line = {"checked_at": now.isoformat(timespec="seconds"), **{k: meta[k] for k in META_FIELDS}}
        append_jsonl(cache / "checks" / "run_availability.jsonl", line)
    except Exception as e:  # noqa: BLE001 - this is bookkeeping, the check goes on whatever happened
        print(f"warning: couldn't log ECMWF run availability ({type(e).__name__}: {e})")


async def check(cfg: dict, http: Http, now: datetime) -> tuple[list[dict], Counter]:
    """Tomorrow's open city-days vs live books. Returns (picks, skip counts). Writes only the run-availability
    log; picks are logged by the caller."""
    cache, start = Path(cfg["weather"]["cache_dir"]), date.fromisoformat(cfg["weather"]["start_date"])
    await log_run_availability(http, cache, now)
    series = cfg["weather"]["series"]
    history, _ = clean(await download_events(http, series, cache, closed=True, refresh=False), start, closed=True)
    upcoming, skips = clean(await download_events(http, series, cache, closed=False, refresh=False), start, closed=False)
    skips.pop("before start", None)
    stations = await load_stations(http, {d.station for d in history + upcoming if d.station}, cache / "stations.json")
    assembled, _ = assemble(history, stations, cache)

    picks = []
    for cd in upcoming:
        st = stations.get(cd.station or "")
        if st is None:
            skips["no station"] += 1
            continue
        if cd.target != now.astimezone(ZoneInfo(st.tz)).date() + timedelta(days=1):
            skips["not tomorrow"] += 1
            continue
        past = [
            p for p in assembled
            if p.cd.series == cd.series and p.station.code == st.code
            and p.cd.resolved_at is not None and p.cd.resolved_at < now
        ]
        if len(past) < MIN_PAST_DAYS:
            skips["warm-up"] += 1
            continue
        got = await ensure_with_waits(http, cache, st, now, now)
        high = daily_high(got[1], cd.target, st.tz) if got else None
        if high is None:
            skips["no forecast"] += 1
            continue
        books, _ = await fetch_books(
            http, [b.yes_token for b in cd.buckets], 100, cache / "checks" / f"{now:%Y-%m-%dT%H%MZ}" / "books.jsonl"
        )
        mids, asks, fillable = zip(*(_book_side(books.get(b.yes_token)) for b in cd.buckets))
        if None in mids:
            skips["no two-sided book"] += 1
            continue
        if not sum_ok(mids):
            skips["price sum off"] += 1
            continue
        bias, sigma = fit_days(past)
        probs = bucket_probs(high + bias, sigma, cd.buckets)
        fee_rate = cd.fee_rate if cd.fee_rate is not None else FEE_RATE
        i = choose(probs, asks, 0.0, fee_rate)
        if i is None:
            skips["no bet"] += 1
            continue
        cost = cost_per_share(asks[i], 0.0, fee_rate)
        minutes = round((now - entry_time(cd.target, st.tz)).total_seconds() / 60)
        picks.append(
            {
                "logged_at": now.isoformat(timespec="seconds"),
                "slug": cd.slug,
                "series": cd.series,
                "station": st.code,
                "target": str(cd.target),
                "run": f"{got[0]:%Y-%m-%dT%H}",
                "high_c": high,
                "bias": round(bias, 3),
                "sigma": round(sigma, 3),
                "n_past": len(past),
                "bucket": cd.buckets[i].label,
                "prob": round(probs[i], 4),
                "ask": asks[i],
                "fee": float(taker_fee_per_share(Decimal(str(fee_rate)), 1, Decimal(str(asks[i])))),
                "cost": cost,
                "edge": round(probs[i] - cost, 4),
                "fillable_usd": fillable[i],
                "stake": STAKE,
                "comparable": abs(minutes) <= COMPARABLE_MINUTES,
                "minutes_from_entry": minutes,
                "result": "",
                "profit": "",
                "scored_at": "",
            }
        )
    return picks, skips


def append_picks(path: Path, picks: list[dict]) -> int:
    """Append-only. A city-day gets at most one comparable and one non-comparable pick, the first logged."""
    new_file = not path.exists()
    seen = set()
    if not new_file:
        with open(path, encoding="utf-8-sig", newline="") as f:
            seen = {(r["slug"], r["comparable"]) for r in csv.DictReader(f)}
    fresh = []
    for p in picks:
        key = (p["slug"], str(p["comparable"]))
        if key not in seen:
            seen.add(key)
            fresh.append(p)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8-sig" if new_file else "utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        if new_file:
            w.writeheader()
        w.writerows(fresh)
    return len(fresh)


async def score(http: Http, path: Path, now: datetime) -> int:
    """Fill result/profit/scored_at for picks whose market has resolved. Other columns are never changed."""
    if not path.exists():
        return 0
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    outcomes: dict[str, CityDay | None] = {}
    updated = 0
    for row in rows:
        if row["result"]:
            continue
        slug = row["slug"]
        if slug not in outcomes:
            found = await http.get_json(GAMMA + "/events", params={"slug": slug})
            event = found[0] if found else None
            try:
                outcomes[slug] = parse_event(event, closed=True) if event and event.get("closed") else None
            except Skip:  # closed but not settled yet
                outcomes[slug] = None
        cd = outcomes[slug]
        if cd is None:
            continue
        won = next(b.won for b in cd.buckets if b.label == row["bucket"])
        row["result"] = "won" if won else "lost"
        row["profit"] = round(settle(float(row["cost"]), won, float(row["stake"])), 4)
        row["scored_at"] = now.isoformat(timespec="seconds")
        updated += 1
    if updated:
        tmp = path.with_name(path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=COLUMNS)
            w.writeheader()
            w.writerows(rows)
        os.replace(tmp, path)
    return updated

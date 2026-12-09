"""What `pmscan backtest`, `check` and `score` do, end to end."""

from datetime import date, datetime, timezone
from pathlib import Path

from pmscan.http import Http
from pmscan.weather.backtest import assemble, brier_rows, place_bets, score_days
from pmscan.weather.events import clean, download_events
from pmscan.weather.forecasts import QuotaExhausted, download_forecasts, entry_time
from pmscan.weather.prices import download_prices
from pmscan.weather.rule import ADDED_COST, ADDED_COST_ALT
from pmscan.weather.stations import load_stations
from pmscan.weather.summary import bootstrap_range, stats, verdict, write_summary


def _paths(cfg: dict) -> tuple[Path, date]:
    w = cfg["weather"]
    return Path(w["cache_dir"]), date.fromisoformat(w["start_date"])


async def download(cfg: dict, http: Http, now: datetime, refresh_events: bool, max_forecast_calls: int | None) -> dict:
    """Fill the cache: closed events, stations, prices at entry, then one forecast run per city-day (oldest first)."""
    cache, start = _paths(cfg)
    print("closed weather events...", flush=True)
    raws = await download_events(http, cfg["weather"]["series"], cache, closed=True, refresh=refresh_events)
    days, clean_skips = clean(raws, start, closed=True)
    stations = await load_stations(http, {d.station for d in days if d.station}, cache / "stations.json")
    known = [(d, stations[d.station], entry_time(d.target, stations[d.station].tz)) for d in days if d.station in stations]
    print(f"  {len(days):,} city-days, {len(known):,} with a known station", flush=True)
    print("prices at entry (clob)...", flush=True)
    prices = await download_prices(http, cache, [(d, entry) for d, _, entry in known])
    print("forecasts (open-meteo single runs)...", flush=True)
    counts = await download_forecasts(http, cache, [(st, entry) for _, st, entry in known], now, max_forecast_calls)
    return {
        "city_days": len(days),
        "forecast_jobs": len(known),
        "prices": prices,
        "forecasts": counts,
        "days": days,
        "clean_skips": clean_skips,
        "stations": stations,
    }


ASSEMBLE_STEPS = ["no station", "station not found", "closed at or before entry", "no forecast", "forecast incomplete"]
SCORE_STEPS = ["warm-up", "no price", "price sum off"]


async def backtest(
    cfg: dict, http: Http, now: datetime, refresh_events: bool, max_forecast_calls: int | None
) -> tuple[Path, str]:
    """Download whatever isn't cached yet, then run the frozen rule offline and write summary.md."""
    cache, start = _paths(cfg)
    got = await download(cfg, http, now, refresh_events, max_forecast_calls)
    if got["forecasts"].get("stopped_at_budget"):
        raise QuotaExhausted("stopped at --max-forecast-calls before every forecast was cached")
    for what in ("prices", "forecasts"):
        if got[what].get("failed"):
            print(f"warning: {got[what]['failed']} {what} downloads failed; they show up as skips. rerun to retry.")

    print("running the rule...", flush=True)
    assembled, assemble_skips = assemble(got["days"], got["stations"], cache)
    scored, score_skips = score_days(assembled)
    bets, bets_4c = place_bets(scored, ADDED_COST), place_bets(scored, ADDED_COST_ALT)
    rows = brier_rows(scored)

    cs = got["clean_skips"]
    events = len(got["days"]) + sum(n for k, n in cs.items() if k != "before start")
    funnel = [(f"events since {start}", events)]
    funnel += [(k, n) for k, n in sorted(cs.items()) if k != "before start"]
    funnel += [("city-days", len(got["days"]))]
    funnel += [(k, assemble_skips[k]) for k in ASSEMBLE_STEPS]
    funnel += [(k, score_skips[k]) for k in SCORE_STEPS]
    funnel += [("test days (priced, after warm-up)", len(scored)), (f"bets at {ADDED_COST * 100:.0f}c added cost", len(bets))]

    meta = {"generated": now.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}
    path = write_summary(Path(cfg["weather"]["backtest_dir"]), bets, bets_4c, rows, funnel, meta)
    lo, _ = bootstrap_range(bets)
    return path, verdict(stats(bets)["profit"], lo, stats(bets_4c)["profit"])

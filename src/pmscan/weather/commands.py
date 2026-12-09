"""What `pmscan backtest`, `check` and `score` do, end to end."""

from datetime import date, datetime, timezone
from pathlib import Path

from pmscan.http import Http
from pmscan.weather import diagnostics, provenance
from pmscan.weather.backtest import assemble, brier_rows, common_days, coverage_by_month, place_bets, score_days
from pmscan.weather.datacheck import price_file_holes
from pmscan.weather.engines import EcmwfLag24
from pmscan.weather.events import clean, download_events
from pmscan.weather.forecasts import MODEL, QuotaExhausted, download_forecasts, entry_time
from pmscan.weather.prices import download_prices
from pmscan.weather.rule import ADDED_COST, ADDED_COST_ALT
from pmscan.weather.stations import load_stations
from pmscan.weather.summary import headline, write_summary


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


ASSEMBLE_STEPS = ["no station", "station not found", "closed at or before entry", "forecast not downloaded",
                  "no run at source", "forecast incomplete"]
SCORE_STEPS = ["warm-up", "prices not downloaded", "no price at entry", "price sum off"]


def saved_books(cache: Path) -> tuple[list[Path], list[Path]]:
    """Live books saved by `check` (data/cache/checks/*/books.jsonl) and scanner runs next to the cache
    (data/<run>/markets.parquet)."""
    return sorted(cache.glob("checks/*/books.jsonl")), sorted(cache.parent.glob("*/markets.parquet"))


def missing_counts(assemble_skips, assembled, downloads: dict) -> dict:
    """What the cache lacks. Any nonzero count means the sample isn't complete."""
    return {
        "forecast runs not downloaded": assemble_skips["forecast not downloaded"],
        "price files not downloaded": sum(1 for d in assembled if d.mids is None),
        "forecast downloads failed": (downloads.get("forecasts") or {}).get("failed", 0),
        "price downloads failed": (downloads.get("prices") or {}).get("failed", 0),
    }


def run_rule(cfg: dict, city_days, clean_skips, stations, downloads: dict, now: datetime,
             allow_incomplete: bool = False) -> tuple[Path, str]:
    """Offline: the frozen rule over the cache, then summary.md. Returns (path, verdict or INCOMPLETE)."""
    cache, start = _paths(cfg)
    assembled, assemble_skips = assemble(city_days, stations, cache)
    scored, score_skips = score_days(assembled)
    bets, bets_4c = place_bets(scored, ADDED_COST), place_bets(scored, ADDED_COST_ALT)
    rows = brier_rows(scored)

    events = len(city_days) + sum(n for k, n in clean_skips.items() if k != "before start")
    funnel = [(f"events since {start}", events)]
    funnel += [(k, n) for k, n in sorted(clean_skips.items()) if k != "before start"]
    funnel += [("city-days", len(city_days))]
    funnel += [(k, assemble_skips[k]) for k in ASSEMBLE_STEPS]
    funnel += [(k, score_skips[k]) for k in SCORE_STEPS]
    funnel += [("test days (priced, after warm-up)", len(scored)), (f"bets at {ADDED_COST * 100:.0f}c added cost", len(bets))]

    missing = missing_counts(assemble_skips, assembled, downloads)
    meta = {"generated": now.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "provenance": provenance.stamp(scored, MODEL)}
    diag = diagnostics.cost_lines(scored, bets, diagnostics.spread_by_band(*saved_books(cache)))
    diag += diagnostics.score_lines(rows)
    diag += diagnostics.fit_lines(scored, bets, rows)
    diag += diagnostics.placebo_lines(assembled)
    diag += diagnostics.breakdown_lines(bets, rows)
    lagged = EcmwfLag24(cache)
    same = common_days({MODEL: assembled, lagged.name: assemble(city_days, stations, cache, engine=lagged)[0]})
    diag += diagnostics.lag_lines(same, MODEL, lagged.name)
    path = write_summary(Path(cfg["weather"]["backtest_dir"]), bets, bets_4c, rows, funnel, meta,
                         coverage=coverage_by_month(city_days, assembled), missing=missing,
                         holes=price_file_holes(cache, city_days), allow_incomplete=allow_incomplete,
                         diagnostics=diag)
    return path, headline(bets, bets_4c, missing, allow_incomplete)


async def backtest(
    cfg: dict, http: Http, now: datetime, refresh_events: bool, max_forecast_calls: int | None,
    allow_incomplete: bool = False,
) -> tuple[Path, str]:
    """Download whatever isn't cached yet, then run the frozen rule offline and write summary.md."""
    got = await download(cfg, http, now, refresh_events, max_forecast_calls)
    if got["forecasts"].get("stopped_at_budget"):
        raise QuotaExhausted("stopped at --max-forecast-calls before every forecast was cached")
    for what in ("prices", "forecasts"):
        if got[what].get("failed"):
            print(f"warning: {got[what]['failed']} {what} downloads failed. rerun to retry.")

    print("running the rule...", flush=True)
    return run_rule(cfg, got["days"], got["clean_skips"], got["stations"], got, now, allow_incomplete)

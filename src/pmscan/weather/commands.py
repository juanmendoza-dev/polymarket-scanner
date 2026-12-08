"""What `pmscan backtest`, `check` and `score` do, end to end."""

from datetime import date, datetime
from pathlib import Path

from pmscan.http import Http
from pmscan.weather.events import clean, download_events
from pmscan.weather.forecasts import download_forecasts, entry_time
from pmscan.weather.stations import load_stations


def _paths(cfg: dict) -> tuple[Path, date]:
    w = cfg["weather"]
    return Path(w["cache_dir"]), date.fromisoformat(w["start_date"])


async def download(cfg: dict, http: Http, now: datetime, refresh_events: bool, max_forecast_calls: int | None) -> dict:
    """Fill the cache: closed events, stations, then one forecast run per city-day (oldest first)."""
    cache, start = _paths(cfg)
    print("closed weather events...", flush=True)
    raws = await download_events(http, cfg["weather"]["series"], cache, closed=True, refresh=refresh_events)
    days, _ = clean(raws, start, closed=True)
    stations = await load_stations(http, {d.station for d in days if d.station}, cache / "stations.json")
    jobs = [
        (stations[d.station], entry_time(d.target, stations[d.station].tz)) for d in days if d.station in stations
    ]
    print(f"  {len(days):,} city-days, {len(jobs):,} with a known station", flush=True)
    print("forecasts (open-meteo single runs)...", flush=True)
    counts = await download_forecasts(http, cache, jobs, now, max_forecast_calls)
    return {"city_days": len(days), "forecast_jobs": len(jobs), "forecasts": counts}

"""Station coordinates (aviationweather.gov) and IANA time zone (Open-Meteo), cached in one JSON file."""

from dataclasses import dataclass
from pathlib import Path

from pmscan.http import Http
from pmscan.rawio import read_json, write_json_atomic

STATION_INFO = "https://aviationweather.gov/api/data/stationinfo"
TZ_LOOKUP = "https://api.open-meteo.com/v1/forecast"


@dataclass(frozen=True)
class Station:
    code: str
    lat: float
    lon: float
    tz: str


async def load_stations(http: Http, codes: set[str], cache_path: Path) -> dict[str, Station]:
    """Known stations by code. Codes the station API doesn't know are cached as null and left out."""
    cache = read_json(cache_path) if cache_path.exists() else {}
    missing = sorted(c for c in codes if c not in cache)
    if missing:
        info = await http.get_json(STATION_INFO, params={"ids": ",".join(missing), "format": "json"})
        found = {s["icaoId"]: s for s in info if s.get("icaoId") in missing}
        known = [c for c in missing if c in found]
        if known:
            tz = await http.get_json(
                TZ_LOOKUP,
                params={
                    "latitude": ",".join(str(found[c]["lat"]) for c in known),
                    "longitude": ",".join(str(found[c]["lon"]) for c in known),
                    "timezone": "auto",
                    "forecast_days": 1,
                },
            )
            tz = tz if isinstance(tz, list) else [tz]
            for c, t in zip(known, tz):
                cache[c] = {"lat": found[c]["lat"], "lon": found[c]["lon"], "tz": t["timezone"]}
        for c in missing:
            cache.setdefault(c, None)
        write_json_atomic(cache_path, cache)
    return {c: Station(c, **cache[c]) for c in codes if cache.get(c)}

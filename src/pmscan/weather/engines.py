"""Forecast engines: where a city-day's forecast comes from. Everything else (prices, costs, the model, the rule,
the verdict) is shared and takes no engine input, so engines can be compared on equal terms.

An engine answers, from its cache only: for this station and entry time, which run would a trader have had, when
was it available, and what are its hourly temperatures (UTC times, °C). The harness checks the timing and computes
the daily high with the shared local-day window, so no engine can use its own day definition.

The default engine is the ECMWF IFS 0.25 single-run cache the rule was written for; its layout
(data/cache/forecasts/<station>/<run>.json) is unchanged. A new engine keeps its files under
data/cache/engines/<name>/ (see engine_dir). For engines built on AI weather models, available_at must be when a
trader could really have had the forecast: initial conditions as they were operationally available at the time
(not a reanalysis like ERA5, which comes out days later), training data that ends before the first test date,
and compute time counted in.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Protocol
from zoneinfo import ZoneInfo

from pmscan.weather.forecasts import MODEL, daily_high, entry_time, forecast_status, load_forecast
from pmscan.weather.rule import RUN_LEAD_HOURS
from pmscan.weather.stations import Station


class LookaheadError(Exception):
    """An engine offered a forecast that wasn't available yet at entry."""


@dataclass(frozen=True)
class EngineForecast:
    run: datetime  # initialisation time, UTC
    available_at: datetime  # when a trader could have had it, UTC
    hourly: dict  # {"time": [UTC ISO strings], "temperature_2m": [°C]}


class Engine(Protocol):
    name: str

    def forecast(self, station: Station, entry: datetime) -> EngineForecast | None:
        """Cache only, never downloads. None if there's no usable forecast."""

    def status(self, station: Station, entry: datetime) -> str:
        """Why forecast() gave None: "not downloaded" or "unavailable at source" ("ok" otherwise)."""


def engine_dir(cache_dir: Path, name: str) -> Path:
    return Path(cache_dir) / "engines" / name


class EcmwfOpenMeteo:
    """The rule's own forecast: the latest ECMWF IFS 0.25 run that started RUN_LEAD_HOURS before entry."""

    name = MODEL

    def __init__(self, cache_dir: Path):
        self.cache_dir = Path(cache_dir)

    def forecast(self, station: Station, entry: datetime) -> EngineForecast | None:
        got = load_forecast(self.cache_dir, station.code, entry)
        if got is None:
            return None
        run, hourly = got
        return EngineForecast(run, run + timedelta(hours=RUN_LEAD_HOURS), hourly)

    def status(self, station: Station, entry: datetime) -> str:
        return forecast_status(self.cache_dir, station.code, entry)


class EcmwfLag24:
    """Free lead-time sensitivity: for target D, the run the rule chose for D-1, about 24h older. Each cached run
    has 96 hours, so it normally covers D's local day too, and nothing new has to be downloaded. If it doesn't
    cover the day, the day counts as "forecast incomplete"."""

    name = MODEL + "_lag24"

    def __init__(self, cache_dir: Path):
        self.cache_dir = Path(cache_dir)

    @staticmethod
    def previous_entry(station: Station, entry: datetime) -> datetime:
        target = entry.astimezone(ZoneInfo(station.tz)).date() + timedelta(days=1)
        return entry_time(target - timedelta(days=1), station.tz)

    def forecast(self, station: Station, entry: datetime) -> EngineForecast | None:
        got = load_forecast(self.cache_dir, station.code, self.previous_entry(station, entry))
        if got is None:
            return None
        run, hourly = got
        return EngineForecast(run, run + timedelta(hours=RUN_LEAD_HOURS), hourly)

    def status(self, station: Station, entry: datetime) -> str:
        return forecast_status(self.cache_dir, station.code, self.previous_entry(station, entry))


def engine_high(engine: Engine, station: Station, target: date, entry: datetime) -> tuple[EngineForecast, float | None] | None:
    """The engine's forecast and its daily high over the local target day. Raises LookaheadError if the forecast
    wasn't available by entry."""
    fc = engine.forecast(station, entry)
    if fc is None:
        return None
    if fc.available_at > entry:
        raise LookaheadError(f"{engine.name}: run {fc.run} for {station.code} {target} was available at "
                             f"{fc.available_at}, after entry {entry}")
    return fc, daily_high(fc.hourly, target, station.tz)

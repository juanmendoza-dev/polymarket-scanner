import copy
import json
import re
import tomllib
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path, PurePath, PureWindowsPath
from zoneinfo import ZoneInfo

import pytest

from conftest import load_fixture
from pmscan import cli
from pmscan.rawio import write_json_atomic
from pmscan.weather import datacheck
from pmscan.weather.events import parse_event
from pmscan.weather.forecasts import candidate_runs, entry_time, run_path

UTC = timezone.utc
CHICAGO = load_fixture("weather/closed_events.json")[0]  # KORD, buckets "41°F or below" .. "60°F or higher"
TZ = "America/Chicago"
FORBIDDEN = ("profit", "brier", "verdict", "win rate", "log score")


def _hourly(run, value=8.0):
    return {"time": [(run + timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M") for h in range(96)],
            "temperature_2m": [value] * 96}


def _event(target: date, winner: str, closed_at: datetime) -> dict:
    e = copy.deepcopy(CHICAGO)
    e["slug"] = e["id"] = f"chicago-{target}"
    e["eventDate"] = str(target)
    e["closedTime"] = closed_at.isoformat()
    for m in e["markets"]:
        m["closedTime"] = closed_at.isoformat()
        m["outcomePrices"] = json.dumps(["1", "0"] if m["groupItemTitle"] == winner else ["0", "1"])
    return e


def build_cache(tmp_path):
    cache = tmp_path / "data" / "cache"
    events = []
    for k in range(40):
        target = date(2026, 10, 1) + timedelta(days=k)
        next_morning = datetime.combine(target + timedelta(days=1), time(8), tzinfo=UTC)
        events.append(_event(target, "46-47°F", next_morning))
    # day 35 closed at 15:00 local on its own target day because the top bucket won
    t35 = date(2026, 10, 1) + timedelta(days=35)
    events[35] = _event(t35, "60°F or higher", datetime.combine(t35, time(15), tzinfo=ZoneInfo(TZ)).astimezone(UTC))
    # day 36 closed before its own entry (lowest bucket)
    t36 = t35 + timedelta(days=1)
    events[36] = _event(t36, "41°F or below", entry_time(t36, TZ) - timedelta(hours=2))
    write_json_atomic(cache / "events" / "closed" / "chicago-daily-weather.json", events)
    write_json_atomic(cache / "stations.json", {"KORD": {"lat": 41.96, "lon": -87.93, "tz": TZ}, "ZZZZ": None})

    for k, e in enumerate(events):
        cd = parse_event(e, closed=True)
        entry = entry_time(cd.target, TZ)
        runs = candidate_runs(entry)
        if k == 5:
            pass  # forecast not downloaded
        elif k == 6:
            write_json_atomic(run_path(cache, "KORD", runs[0]), {"unavailable": "not available"})
            write_json_atomic(run_path(cache, "KORD", runs[1]), _hourly(runs[1]))
        else:
            write_json_atomic(run_path(cache, "KORD", runs[0]), _hourly(runs[0]))
        if k == 7:
            continue  # price file not downloaded
        ts = int(entry.timestamp())
        age = 4 * 3600 if k == 8 else 1800
        history = {b.yes_token: [{"t": ts - age, "p": 0.5 if b.label == "46-47°F" else 0.05}] for b in cd.buckets}
        if k == 9:
            history.pop(cd.buckets[0].yes_token)
        write_json_atomic(cache / "prices" / cd.series / f"{cd.target}.json", {"entry_ts": ts, "history": history})
    return cache


def cfg_for(tmp_path):
    return {"weather": {"cache_dir": str(tmp_path / "data" / "cache"), "start_date": "2026-04-03",
                        "series": ["chicago-daily-weather", "london-daily-weather"]}}


def _row(text, first_cell):
    line = next(l for l in text.splitlines() if l.startswith(f"| {first_cell} |"))
    return [c.strip() for c in line.strip("|").split("|")]


def test_report_has_every_section_and_the_right_counts(tmp_path):
    build_cache(tmp_path)
    text = datacheck.report(cfg_for(tmp_path))
    for heading in ("## Coverage by target month", "## Funnel", "## Early closes", "## Price age at entry",
                    "## Resolution source", "## Stations", "## Forecast run used", "## Price files with holes"):
        assert heading in text, heading

    # October is days 0-30: day 5 has no forecast, days 7 (no file) and 9 (a bucket with no history) aren't priced
    assert _row(text, "2026-10") == ["2026-10", "31", "30", "28"]
    assert _row(text, "2026-11") == ["2026-11", "9", "8", "8"]  # day 36 (Nov 6) closed before its entry
    assert "Not downloaded: forecast runs 1, price files 1." in text
    assert "Series with no events file: london-daily-weather." in text
    assert _row(text, "closed at or before entry") == ["closed at or before entry", "1"]
    # the old filter dropped day 35 (top won) and day 36 (lowest won, closed even before entry)
    assert _row(text, "old filter dropped") == ["old filter dropped", "1 (50%)", "0 (0%)", "1 (50%)", "2"]
    assert _row(text, "all city-days with a station") == ["all city-days with a station", "1 (2%)", "38 (95%)",
                                                          "1 (2%)", "40"]
    ages = _row(text, "mid 5c or more")
    assert ages[1] == f"{36 * 11 + 10:,}"  # 38 days with a forecast, 37 with a price file, day 9 has 10 of 11
    assert ages[2] == "0.5h"
    assert ages[3:] == ["2.7%", "2.7%", "0.0%"]  # day 8's 11 points are 4h old
    assert _row(text, "metar")[1:] == ["31", "9"]
    assert _row(text, "chicago-daily-weather")[:3] == ["chicago-daily-weather", "KORD", "2026-10-01"]
    assert _row(text, "primary") == ["primary", "37"] and _row(text, "-6h fallback") == ["-6h fallback", "1"]
    assert "1 have at least one bucket with no history at all (1 buckets)" in text
    assert "Events whose own seriesSlug differs from the series file they were saved in: none." in text


def test_unpriced_days_by_which_bucket_won(tmp_path):
    cache = build_cache(tmp_path)
    # day 35 (top won) gets a bucket whose only point is after entry: no price at entry, but not a hole
    cd = parse_event(json.loads((cache / "events" / "closed" / "chicago-daily-weather.json").read_text(
        encoding="utf-8"))[35], closed=True)
    path = cache / "prices" / cd.series / f"{cd.target}.json"
    body = json.loads(path.read_text(encoding="utf-8"))
    body["history"][cd.buckets[0].yes_token] = [{"t": body["entry_ts"] + 60, "p": 0.05}]
    write_json_atomic(path, body)
    text = datacheck.report(cfg_for(tmp_path))
    # day 9 (middle won) has a bucket with no history at all
    assert _row(text, "no price at entry") == ["no price at entry", "0 (0%)", "1 (50%)", "1 (50%)", "2"]
    # 40 days, less day 36 (closed before entry), day 5 (no forecast) and day 7 (no price file)
    assert _row(text, "all days with a price file") == ["all days with a price file", "0 (0%)", "36 (97%)",
                                                        "1 (3%)", "37"]
    assert "1 have at least one bucket with no history at all (1 buckets)" in text  # day 35 isn't a hole


def test_report_contains_no_results(tmp_path):
    build_cache(tmp_path)
    text = datacheck.report(cfg_for(tmp_path)).lower()
    for word in FORBIDDEN:
        assert word not in text, word
    assert not re.search(r"\bbets?\b", text)


def test_no_cache_says_so(tmp_path):
    path, text = datacheck.run(cfg_for(tmp_path))
    assert path is None and "no cache" in text


def toml_path(path: PurePath) -> str:
    """A path as a TOML string, with forward slashes. Written as-is, a Windows path breaks the file: in a TOML
    basic string the \\U of C:\\Users starts a unicode escape."""
    return '"' + path.as_posix() + '"'


def test_toml_path_survives_a_windows_path():
    p = PureWindowsPath(r"C:\Users\x\AppData\Local\Temp\pytest-0\data\cache")
    with pytest.raises(tomllib.TOMLDecodeError):
        tomllib.loads(f'cache_dir = "{p}"\n')  # the old way
    got = tomllib.loads(f"cache_dir = {toml_path(p)}\n")["cache_dir"]
    assert PureWindowsPath(got) == p


def test_cli_writes_the_report_next_to_the_cache(tmp_path, capsys):
    build_cache(tmp_path)
    conf = tmp_path / "config.toml"
    w = cfg_for(tmp_path)["weather"]
    conf.write_text(f'[weather]\ncache_dir = {toml_path(Path(w["cache_dir"]))}\nstart_date = "2026-04-03"\n'
                    'series = ["chicago-daily-weather"]\n', encoding="utf-8")
    assert cli.main(["datacheck", "--config", str(conf)]) == 0
    assert (tmp_path / "data" / "datacheck.md").exists()
    assert "# Weather data check" in capsys.readouterr().out

import copy
import json
import math
from datetime import date, datetime, timezone

import httpx
import pytest

from conftest import load_fixture
from pmscan.http import Http
from pmscan.weather.events import (
    REQUESTED,
    Skip,
    clean,
    download_events,
    parse_event,
    parse_label,
    resolution_source,
    station_from_text,
    station_table,
)
from test_http import CFG

CHICAGO, LONDON = load_fixture("weather/closed_events.json")
OPEN_EVENT = load_fixture("weather_event.json")


@pytest.mark.parametrize(
    "label, expected",
    [
        ("38-39°F", (37.5, 39.5, "F")),
        ("25–26°F", (24.5, 26.5, "F")),
        ("13°C", (12.5, 13.5, "C")),
        ("-2°C or below", (-math.inf, -1.5, "C")),
        ("−1°C", (-1.5, -0.5, "C")),
        ("-3°C or higher", (-3.5, math.inf, "C")),
        ("56°F or higher", (55.5, math.inf, "F")),
        ("37°F or below", (-math.inf, 37.5, "F")),
    ],
)
def test_parse_label(label, expected):
    assert parse_label(label) == expected


@pytest.mark.parametrize("label", ["foo", "38-39", "", "38-39°K"])
def test_parse_label_unknown_shape_skips(label):
    with pytest.raises(Skip, match="bad label"):
        parse_label(label)


@pytest.mark.parametrize(
    "text, code",
    [
        ("https://aviationweather.gov/api/data/metar?ids=KORD&format=raw", "KORD"),
        ("https://www.wunderground.com/history/daily/us/ga/atlanta/KATL", "KATL"),
        ("see https://x.gov/product.php?site=klax&product=CLI", "KLAX"),
        ("no station here", None),
    ],
)
def test_station_from_text(text, code):
    assert station_from_text(text) == code


def test_parse_closed_fahrenheit_event():
    cd = parse_event(CHICAGO, closed=True)
    assert cd.series == "chicago-daily-weather"
    assert cd.target == date(2026, 11, 16)
    assert cd.station == "KORD"
    assert len(cd.buckets) == 11
    assert [b.label for b in cd.buckets if b.won] == ["52-53°F"]
    assert cd.buckets[0].lo == -math.inf and cd.buckets[-1].hi == math.inf
    assert all(b.unit == "F" for b in cd.buckets)
    assert cd.buckets[0].yes_token == json.loads(CHICAGO["markets"][0]["clobTokenIds"])[0]
    assert cd.resolved_at == datetime(2026, 11, 17, 7, 9, 58, 926505, tzinfo=timezone.utc)
    assert cd.fee_rate == 0.01


def test_parse_closed_celsius_event():
    cd = parse_event(LONDON, closed=True)
    assert cd.station == "EGLC"
    assert all(b.unit == "C" for b in cd.buckets)
    assert [b.label for b in cd.buckets if b.won] == ["13°C"]


def test_yes_token_follows_outcomes_order():
    raw = copy.deepcopy(CHICAGO)
    for m in raw["markets"]:
        m["outcomes"] = json.dumps(["No", "Yes"])
        m["clobTokenIds"] = json.dumps(list(reversed(json.loads(m["clobTokenIds"]))))
        m["outcomePrices"] = json.dumps(list(reversed(json.loads(m["outcomePrices"]))))
    cd = parse_event(raw, closed=True)
    assert cd.buckets[0].yes_token == json.loads(CHICAGO["markets"][0]["clobTokenIds"])[0]
    assert [b.label for b in cd.buckets if b.won] == ["52-53°F"]


def test_parse_open_event_has_no_winner():
    cd = parse_event(OPEN_EVENT, closed=False)
    assert cd.target == date(2026, 12, 8)
    assert all(b.won is None for b in cd.buckets)
    assert cd.resolved_at is None


def test_gap_in_buckets_skips():
    raw = copy.deepcopy(CHICAGO)
    del raw["markets"][3]
    with pytest.raises(Skip, match="buckets not contiguous"):
        parse_event(raw, closed=True)


def test_two_winners_skip():
    raw = copy.deepcopy(CHICAGO)
    raw["markets"][0]["outcomePrices"] = json.dumps(["1", "0"])
    with pytest.raises(Skip, match="no single winner"):
        parse_event(raw, closed=True)


def test_unsettled_prices_skip():
    raw = copy.deepcopy(CHICAGO)
    for m in raw["markets"]:
        m["outcomePrices"] = json.dumps(["0.5", "0.5"])
    with pytest.raises(Skip, match="no single winner"):
        parse_event(raw, closed=True)


def _twin(raw, slug):
    t = copy.deepcopy(raw)
    t["slug"], t["id"] = slug, slug
    return t


def test_clean_drops_arch_twin_keeps_lone_arch():
    lone_arch = _twin(LONDON, "arch-" + LONDON["slug"])
    raws = [CHICAGO, _twin(CHICAGO, "arch-" + CHICAGO["slug"]), lone_arch]
    days, skips = clean(raws, date(2026, 4, 3), closed=True)
    assert sorted(d.slug for d in days) == sorted([CHICAGO["slug"], lone_arch["slug"]])
    assert skips["arch twin"] == 1


def test_clean_skips_ambiguous_twins():
    days, skips = clean([CHICAGO, _twin(CHICAGO, CHICAGO["slug"] + "-2")], date(2026, 4, 3), closed=True)
    assert days == []
    assert skips["duplicate city-day"] == 2


def test_clean_filters_before_start_and_counts_skips():
    bad = copy.deepcopy(CHICAGO)
    bad["markets"][0]["groupItemTitle"] = "weird"
    bad["eventDate"] = "2026-11-17"
    bad["id"] = "bad"
    days, skips = clean([CHICAGO, LONDON, bad], date(2026, 5, 1), closed=True)
    assert [d.slug for d in days] == [CHICAGO["slug"]]
    assert skips["before start"] == 1
    assert skips["bad label"] == 1


def serve_events(pages_by_series):
    calls = []

    def handler(req):
        calls.append(req)
        p = req.url.params
        pages = pages_by_series[p["series_slug"]]
        return httpx.Response(200, json=pages[int(p["offset"]) // 100])

    return httpx.MockTransport(handler), calls


@pytest.mark.anyio
async def test_download_events_pages_then_caches(tmp_path):
    full = [{"id": str(i), "slug": f"e{i}"} for i in range(100)]
    transport, calls = serve_events({"a-daily-weather": [full, [{"id": "x", "slug": "x"}] * 3]})
    async with Http(CFG, transport=transport) as http:
        got = await download_events(http, ["a-daily-weather"], tmp_path, closed=True, refresh=False)
        assert len(got) == 103
        assert [c.url.params["offset"] for c in calls] == ["0", "100"]
        assert calls[0].url.params["closed"] == "true"
        assert calls[0].url.params["limit"] == "100"
        again = await download_events(http, ["a-daily-weather"], tmp_path, closed=True, refresh=False)
    assert again == got
    assert len(calls) == 2
    assert (tmp_path / "events" / "closed" / "a-daily-weather.json").exists()


@pytest.mark.anyio
async def test_open_events_are_not_cached(tmp_path):
    transport, calls = serve_events({"a-daily-weather": [[{"id": "1", "slug": "e1"}]]})
    async with Http(CFG, transport=transport) as http:
        await download_events(http, ["a-daily-weather"], tmp_path, closed=False, refresh=False)
        await download_events(http, ["a-daily-weather"], tmp_path, closed=False, refresh=False)
    assert len(calls) == 2
    assert calls[0].url.params["closed"] == "false"
    assert not (tmp_path / "events").exists()


def test_same_event_twice_is_one_city_day():
    """If paging shifts and Gamma returns an event twice, keep one copy instead of dropping both as ambiguous."""
    days, skips = clean([CHICAGO, copy.deepcopy(CHICAGO)], date(2026, 4, 3), closed=True)
    assert [d.slug for d in days] == [CHICAGO["slug"]]
    assert skips == {"duplicate id": 1}


def test_series_is_the_one_requested():
    raw = copy.deepcopy(CHICAGO)
    raw.pop("seriesSlug")
    assert parse_event({**raw, REQUESTED: "chicago-daily-weather"}, closed=True).series == "chicago-daily-weather"
    assert parse_event({**CHICAGO, REQUESTED: "other"}, closed=True).series == "other"
    assert parse_event(CHICAGO, closed=True).series == "chicago-daily-weather"  # falls back to the payload


@pytest.mark.anyio
async def test_download_tags_events_with_the_requested_series_cached_or_not(tmp_path):
    transport, _ = serve_events({"a-daily-weather": [[{"id": "1", "slug": "e1"}]]})
    async with Http(CFG, transport=transport) as http:
        fresh = await download_events(http, ["a-daily-weather"], tmp_path, closed=True, refresh=False)
        cached = await download_events(http, ["a-daily-weather"], tmp_path, closed=True, refresh=False)
    assert fresh == cached == [{"id": "1", "slug": "e1", REQUESTED: "a-daily-weather"}]
    on_disk = json.loads((tmp_path / "events" / "closed" / "a-daily-weather.json").read_text(encoding="utf-8"))
    assert on_disk == [{"id": "1", "slug": "e1"}]  # the cache file stays as fetched


def test_station_table_flags_a_misparsed_code():
    lima = copy.deepcopy(LONDON)
    lima["id"], lima["slug"], lima["eventDate"], lima["seriesSlug"] = "9", "lima", "2026-05-01", "lima-daily-weather"
    lima["resolutionSource"] = "https://www.wunderground.com/history/daily/pe/lima/SPJC"
    lima["description"] = "Highest temperature recorded at Jorge Chavez International Airport (SPJC)."
    for m in lima["markets"]:
        m["resolutionSource"], m["description"] = "", ""
    rows = station_table([CHICAGO, LONDON, lima], date(2026, 4, 3))
    by_series = {r["series"]: r for r in rows}
    assert by_series["lima-daily-weather"]["station"] == "LIMA"
    assert by_series["lima-daily-weather"]["flagged"] == 1
    assert by_series["chicago-daily-weather"] == {"series": "chicago-daily-weather", "station": "KORD",
                                                  "first": "2026-11-16", "last": "2026-11-16", "events": 1, "flagged": 0}
    assert by_series["london-daily-weather"]["flagged"] == 0


def test_resolution_source():
    assert resolution_source(CHICAGO) == "metar"
    assert resolution_source(LONDON) == "wunderground"
    cli = {"resolutionSource": "https://forecast.weather.gov/product.php?site=LOT&product=CLI&issuedby=ORD",
           "description": "", "markets": []}
    assert resolution_source(cli) == "nws-cli"
    assert resolution_source({"resolutionSource": "", "description": "per the METAR reports", "markets": []}) == "metar"
    assert resolution_source({"resolutionSource": "https://example.com", "description": "", "markets": []}) == "other"
    assert parse_event(CHICAGO, closed=True).source == "metar"

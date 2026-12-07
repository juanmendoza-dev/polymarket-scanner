import json

from conftest import load_fixture
from pmscan.parse import orderbook_ok, parse_market


def weather_market():
    return next(m for m in load_fixture("weather_markets.json") if m["groupItemTitle"] == "46-47°F")


def minimal(**over):
    raw = {
        "id": "1",
        "question": "Lakers vs Celtics",
        "outcomes": '["Lakers", "Celtics"]',
        "clobTokenIds": '["tokL", "tokC"]',
        "outcomePrices": '["0.4", "0.6"]',
        "enableOrderBook": True,
        "acceptingOrders": True,
        "endDate": "2026-12-08T12:00:00Z",
    }
    raw.update(over)
    return raw


def test_weather_bucket():
    row = parse_market(weather_market())
    assert row.outcomes == ["Yes", "No"]
    assert row.primary_outcome == "Yes"
    assert len(row.token_ids) == 2
    assert "°F" in row.group_item_title
    assert row.fee_rate == 0.01
    assert row.fee_exponent == 1
    assert row.series_slug.endswith("-daily-weather")
    assert "weather" in row.tags
    assert row.end_date.tzinfo is not None
    assert row.volume_24h > 0
    assert orderbook_ok(row)


def test_keyset_page_parses_all():
    rows = [parse_market(m) for m in load_fixture("markets_page.json")["markets"]]
    assert len(rows) == 100
    assert sum(1 for r in rows if r.tags) > 50


def test_non_yes_no_outcomes():
    row = parse_market(minimal())
    assert row.primary_outcome == "Lakers"
    assert row.token_ids[0] == "tokL"
    assert row.outcome_prices == [0.4, 0.6]


def test_null_best_bid_stays_none():
    assert parse_market(minimal(bestBid=None)).gamma_best_bid is None


def test_malformed_token_ids():
    row = parse_market(minimal(clobTokenIds="not json"))
    assert row.token_ids == []
    assert any("clobTokenIds" in n for n in row.notes)


def test_fees_disabled_means_zero():
    assert parse_market(minimal(feesEnabled=False)).fee_rate == 0.0


def test_fee_unknown_noted():
    row = parse_market(minimal(feesEnabled=True))
    assert row.fee_rate is None
    assert "fee rate unknown" in row.notes


def test_missing_events_noted():
    row = parse_market(minimal())
    assert row.event_id is None and row.series_slug is None
    assert any("events" in n for n in row.notes)


def test_tags_fall_back_to_event_tags():
    raw = minimal(events=[{"id": "9", "tags": [{"slug": "NBA"}]}])
    assert parse_market(raw).tags == ["nba"]


def test_not_accepting_orders():
    assert not orderbook_ok(parse_market(minimal(acceptingOrders=False)))


def test_already_decoded_lists_accepted():
    row = parse_market(minimal(outcomes=["A", "B"], clobTokenIds=json.loads('["x","y"]')))
    assert row.outcomes == ["A", "B"] and row.token_ids == ["x", "y"]

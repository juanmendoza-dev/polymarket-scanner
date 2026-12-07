from decimal import Decimal as D

import pytest

from conftest import load_fixture
from pmscan.metrics import (
    best_ask,
    best_bid,
    book_metrics,
    depth_within,
    fill_cost,
    fillable_usd,
    levels,
    taker_fee_per_share,
)

# real API order: bids ascending (best last), asks descending (best last)
BIDS = [{"price": "0.50", "size": "146"}, {"price": "0.51", "size": "6"}]
ASKS = [{"price": "0.60", "size": "100"}, {"price": "0.57", "size": "32"}, {"price": "0.55", "size": "142"}]
BOOK = {"asset_id": "y", "timestamp": "1765000000000", "bids": BIDS, "asks": ASKS}
NO_BOOK = {
    "asset_id": "n",
    "bids": [{"price": "0.45", "size": "142"}],
    "asks": [{"price": "0.50", "size": "100"}, {"price": "0.49", "size": "146"}],
}


def metrics(yes=BOOK, no=NO_BOOK, rate=0.01, exponent=1, slip=2.0):
    return book_metrics(yes, no, rate, exponent, [20, 50, 100], slip)


def test_best_prices_ignore_list_order():
    assert best_bid(levels(BIDS)) == D("0.51")
    assert best_ask(levels(ASKS)) == D("0.55")


def test_spread_mid():
    m = metrics()
    assert m["spread_cents"] == pytest.approx(4.0)
    assert m["mid"] == pytest.approx(0.53)
    assert m["best_bid"] == pytest.approx(0.51)
    assert m["best_ask"] == pytest.approx(0.55)


def test_depth_2c():
    asks, bids = levels(ASKS), levels(BIDS)
    assert depth_within(asks, D("0.55"), D(2), "ask") == (D("174"), D("96.34"))
    assert depth_within(bids, D("0.51"), D(2), "bid")[0] == D("152")
    m = metrics()
    assert m["ask_depth_shares_2c"] == pytest.approx(174)
    assert m["ask_depth_usd_2c"] == pytest.approx(96.34)
    assert m["bid_depth_shares_2c"] == pytest.approx(152)


@pytest.mark.parametrize("ask", ["0.551", "0.333", "0.07", "0.01", "0.55"])
def test_depth_boundary_included(ask):
    edge = D(ask) + D("0.02")
    lv = [(edge, D(10)), (D(ask), D(5)), (edge + D("0.001"), D(99))]
    assert depth_within(lv, D(ask), D(2), "ask")[0] == D(15)


def test_fill_20_and_50_at_best():
    asks = levels(ASKS)
    assert fill_cost(asks, D(20)) == (D("0.55"), D(0))
    assert fill_cost(asks, D(50)) == (D("0.55"), D(0))


def test_fill_100_walks_book():
    avg, slip = fill_cost(levels(ASKS), D(100))
    assert float(avg) == pytest.approx(100 / 180.1, rel=1e-9)
    assert float(slip) == pytest.approx((100 / 180.1 - 0.55) * 100, rel=1e-9)
    m = metrics()
    assert m["fill_cost_100_avg_price"] == pytest.approx(0.555247085, rel=1e-8)
    assert m["fill_cost_100_slippage_cents"] == pytest.approx(0.5247085, rel=1e-6)


def test_fill_insufficient_depth():
    asks = ASKS[1:]
    assert fill_cost(levels(asks), D(100)) is None
    m = metrics(yes=dict(BOOK, asks=asks))
    assert m["fill_cost_100_avg_price"] is None
    assert m["fill_cost_100_slippage_cents"] is None
    assert "insufficient depth for $100" in m["notes"]


def test_fillable_2c():
    assert fillable_usd(levels(ASKS), D(2)) == D("153.14")


def test_fillable_1c():
    assert fillable_usd(levels(ASKS), D(1)) == D("112.84")


def test_fillable_whole_book():
    assert fillable_usd(levels(ASKS), D(10)) == D("156.34")


def test_fee_values():
    assert taker_fee_per_share(D("0.01"), 1, D("0.5")) == D("0.0025")
    assert taker_fee_per_share(D("0.01"), 1, D("0.05")) == D("0.000475")
    assert taker_fee_per_share(D("0.05"), 1, D("0.5")) == D("0.0125")


def test_round_trip_and_entry():
    m = metrics()
    assert m["taker_fee_at_mid_per_share"] == pytest.approx(0.002491)
    assert m["round_trip_cost_cents"] == pytest.approx(4.4982)
    assert m["entry_cost_cents"] == pytest.approx(2.2491)


def test_empty_bid_side():
    m = metrics(yes=dict(BOOK, bids=[]))
    assert m["best_bid"] is None
    assert m["mid"] is None
    assert m["spread_cents"] is None
    assert m["book_empty_side"] is True
    assert m["taker_fee_at_mid_per_share"] is None
    assert m["fill_cost_20_avg_price"] == pytest.approx(0.55)


def test_no_side():
    m = metrics()
    assert m["no_best_ask"] == pytest.approx(0.49)
    assert m["no_fillable_usd_at_max_slippage"] == pytest.approx(121.54)


def test_missing_book():
    m = metrics(yes=None, no=None)
    assert m["best_ask"] is None
    assert m["fillable_usd_at_max_slippage"] is None
    assert "no book" in m["notes"]


def test_unknown_fee_rate():
    m = metrics(rate=None)
    assert m["taker_fee_at_mid_per_share"] is None
    assert m["round_trip_cost_cents"] is None
    assert m["spread_cents"] == pytest.approx(4.0)


def test_fee_exponent_flag():
    assert metrics(exponent=2)["fee_exponent_unexpected"] is True
    assert metrics(exponent=1)["fee_exponent_unexpected"] is False


def test_fixture_books():
    empty = metrics(yes=load_fixture("book_empty_bids.json"), no=None)
    assert empty["book_empty_side"] is True
    thin = metrics(yes=load_fixture("book_thin.json"), no=None)
    assert thin["fill_cost_100_avg_price"] is None


def test_real_weather_book_matches_gamma():
    market = next(m for m in load_fixture("weather_markets.json") if m["groupItemTitle"] == "46-47°F")
    books = {b["asset_id"]: b for b in load_fixture("books_weather.json")}
    import json

    yes_token = json.loads(market["clobTokenIds"])[0]
    m = metrics(yes=books[yes_token], no=None)
    assert m["best_bid"] == pytest.approx(float(market["bestBid"]))
    assert m["best_ask"] == pytest.approx(float(market["bestAsk"]))

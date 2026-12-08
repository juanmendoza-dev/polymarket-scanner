from datetime import datetime, timedelta, timezone

import pytest

from pmscan.config import load_config
from pmscan.filters import fits_bankroll, hours_to_end, passes_prefilter
from pmscan.parse import MarketRow

SCAN = datetime(2026, 12, 8, 14, 30, tzinfo=timezone.utc)
CFG = load_config("config.toml")


def mrow(**kw):
    base = dict(
        enable_order_book=True,
        accepting_orders=True,
        volume_24h=0.0,
        liquidity=0.0,
        end_date=SCAN + timedelta(days=1),
    )
    base.update(kw)
    return MarketRow(**base)


def fit_dict(**kw):
    base = dict(
        passed_prefilter=True,
        book_empty_side=False,
        spread_cents=3.0,
        mid=0.5,
        fillable_usd_at_max_slippage=80.0,
        hours_to_end=24.0,
    )
    base.update(kw)
    return base


def test_hours_to_end():
    assert hours_to_end(SCAN + timedelta(hours=36), SCAN) == 36.0
    assert hours_to_end(None, SCAN) is None


def test_prefilter_thresholds():
    vol, liq = CFG["prefilter"]["min_volume_24h"], CFG["prefilter"]["min_liquidity"]
    assert not passes_prefilter(mrow(volume_24h=vol - 0.01, liquidity=liq - 0.01), SCAN, CFG)
    assert passes_prefilter(mrow(volume_24h=vol), SCAN, CFG)
    assert passes_prefilter(mrow(liquidity=liq), SCAN, CFG)
    assert passes_prefilter(mrow(volume_24h=None, liquidity=liq), SCAN, CFG)


def test_prefilter_past_or_missing_end():
    assert not passes_prefilter(mrow(volume_24h=100, end_date=SCAN), SCAN, CFG)
    assert not passes_prefilter(mrow(volume_24h=100, end_date=None), SCAN, CFG)


def test_prefilter_requires_orderbook():
    assert not passes_prefilter(mrow(volume_24h=100, accepting_orders=False), SCAN, CFG)
    assert not passes_prefilter(mrow(volume_24h=100, enable_order_book=False), SCAN, CFG)


@pytest.mark.parametrize(
    "override, expected",
    [
        ({}, True),
        ({"spread_cents": 5.0}, True),
        ({"spread_cents": 5.01}, False),
        ({"fillable_usd_at_max_slippage": 50.0}, True),
        ({"fillable_usd_at_max_slippage": 49.99}, False),
        ({"hours_to_end": 1.0}, True),
        ({"hours_to_end": 0.99}, False),
        ({"hours_to_end": 720.0}, True),
        ({"hours_to_end": 720.01}, False),
        ({"book_empty_side": True}, False),
        ({"passed_prefilter": False}, False),
        ({"spread_cents": None}, False),
        ({"fillable_usd_at_max_slippage": None}, False),
        ({"hours_to_end": None}, False),
        ({"mid": 0.05}, True),
        ({"mid": 0.0499}, False),
        ({"mid": 0.95}, True),
        ({"mid": 0.9501}, False),
        ({"mid": None}, False),
    ],
)
def test_fits_boundaries(override, expected):
    assert fits_bankroll(fit_dict(**override), CFG) is expected

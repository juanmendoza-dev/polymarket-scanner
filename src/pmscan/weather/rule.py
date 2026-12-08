"""The betting rule, frozen before any results (spec: "The rule"). Don't tune these after seeing results."""

from decimal import Decimal
from typing import Sequence

from pmscan.metrics import taker_fee_per_share

ENTRY_HOUR = 18  # city-local, on the day before the target day
RUN_LEAD_HOURS = 8  # forecast run must have started at least this long before entry
MIN_PAST_DAYS = 30  # resolved days needed before a city-station gets probabilities
SUM_MIN, SUM_MAX = 0.90, 1.10  # bucket mids must sum inside this, else quotes are missing/stale
ADDED_COST = 0.02  # half the 4c spread seen in the scan
ADDED_COST_ALT = 0.04  # the stress case reported next to the verdict
FEE_RATE = 0.01  # weather taker fee
MIN_EDGE = 0.03
MIN_PRICE, MAX_PRICE = 0.05, 0.95
STAKE = 2.0


def cost_per_share(price: float, added: float, fee_rate: float = FEE_RATE) -> float:
    """What one Yes share costs: price + added cost, plus the taker fee at that buy price."""
    p = price + added
    return p + float(taker_fee_per_share(Decimal(str(fee_rate)), 1, Decimal(str(p))))


def sum_ok(mids: Sequence[float | None]) -> bool:
    return None not in mids and SUM_MIN <= sum(mids) <= SUM_MAX


def choose(probs: Sequence[float], prices: Sequence[float], added: float, fee_rate: float = FEE_RATE) -> int | None:
    """Index of the bucket to buy, or None. Takes the largest edge, then checks it clears the bar."""
    edges = [p - cost_per_share(x, added, fee_rate) for p, x in zip(probs, prices)]
    best = max(range(len(edges)), key=edges.__getitem__)
    if edges[best] >= MIN_EDGE and MIN_PRICE <= prices[best] <= MAX_PRICE:
        return best
    return None


def settle(cost: float, won: bool, stake: float = STAKE) -> float:
    return stake / cost * won - stake

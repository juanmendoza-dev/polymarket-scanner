"""A made-up market world for testing the harness, plus two example strategies. No real data anywhere.

Each date has `markets_per_day` Yes/No markets. A market's price is `p` (uniform 20-80c), and Yes really wins with
probability `q = p + noise(edge_sd)`. The "forecast" signal, published 2h before the decision, is `q` itself, so
with edge_sd > 0 it carries a planted edge; with edge_sd = 0 the price is already right. To tempt lookahead, the
world also holds data a strategy must never use: a "late" signal after the decision that is the outcome itself,
and quotes after the decision that drift toward the outcome.
"""

import random
from datetime import date, datetime, time, timedelta, timezone

from pmscan.research.strategy import Dataset, Market, Order, Outcome, Quote, Signal, View

UTC = timezone.utc


def make_world(days: int = 120, markets_per_day: int = 20, edge_sd: float = 0.0, seed: int = 0,
               start: date = date(2026, 4, 1)) -> Dataset:
    rng = random.Random(seed)
    markets, quotes, signals, outcomes = [], [], [], []
    for d in range(days):
        day = start + timedelta(days=d)
        decide = datetime.combine(day - timedelta(days=1), time(18), tzinfo=UTC)
        resolve = datetime.combine(day, time(23), tzinfo=UTC)
        for k in range(markets_per_day):
            mkt = f"{day:%Y%m%d}-{k:02d}"
            p = rng.uniform(0.2, 0.8)
            q = min(0.99, max(0.01, p + rng.gauss(0.0, edge_sd))) if edge_sd else p
            won = rng.random() < q
            markets.append(Market(mkt, day, decide))
            quotes += [
                Quote(decide - timedelta(hours=6), mkt, round(p + rng.uniform(-0.01, 0.01), 4)),
                Quote(decide - timedelta(hours=1), mkt, p),
                Quote(decide + timedelta(hours=3), mkt, (p + won) / 2),  # after the decision: moved toward the outcome
                Quote(resolve - timedelta(hours=1), mkt, 0.97 if won else 0.03),
            ]
            signals += [
                Signal(decide - timedelta(hours=2), mkt, "forecast", q),
                Signal(decide + timedelta(hours=6), mkt, "late", float(won)),  # the outcome, too late to use
            ]
            outcomes.append(Outcome(mkt, resolve, won))
    return Dataset(markets, quotes, signals, outcomes)


class SignalEdge:
    """Buy whichever side the forecast says is cheap by at least `min_edge` after costs."""

    name = "signal_edge"

    def __init__(self, min_edge: float = 0.03, size: float = 2.0):
        self.params = {"min_edge": min_edge, "size": size}

    def __call__(self, view: View):
        for m in view.open_markets():
            if m.decide_at != view.t:
                continue
            forecast, quote = view.signals(m.market_id, "forecast"), view.quote(m.market_id)
            if not forecast or quote is None:
                continue
            prob = forecast[-1].value
            if prob - view.costs.per_share(quote.mid) >= self.params["min_edge"]:
                yield Order(m.market_id, "yes", self.params["size"])
            elif (1 - prob) - view.costs.per_share(1 - quote.mid) >= self.params["min_edge"]:
                yield Order(m.market_id, "no", self.params["size"])


def buy_every_yes(view: View):
    """No information at all: buy Yes on every market at its decision time. Should lose about the costs."""
    return [Order(m.market_id, "yes", 2.0) for m in view.open_markets() if m.decide_at == view.t]

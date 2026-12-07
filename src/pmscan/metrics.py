"""Order book math. Pure functions, Decimal throughout; floats only in book_metrics' output."""

from decimal import Decimal

Level = tuple[Decimal, Decimal]  # (price, shares)

PRECISION = Decimal("1e-12")
USD_PRECISION = Decimal("1e-6")
CENTS = Decimal(100)


def _dec(x) -> Decimal:
    return x if isinstance(x, Decimal) else Decimal(str(x))


def levels(raw: list[dict]) -> list[Level]:
    return [(Decimal(lv["price"]), Decimal(lv["size"])) for lv in raw or []]


def best_bid(bids: list[Level]) -> Decimal | None:
    return max((p for p, _ in bids), default=None)


def best_ask(asks: list[Level]) -> Decimal | None:
    return min((p for p, _ in asks), default=None)


def depth_within(levels_: list[Level], ref: Decimal, cents: Decimal, side: str) -> tuple[Decimal, Decimal]:
    band = _dec(cents) / CENTS
    if side == "ask":
        inside = [(p, s) for p, s in levels_ if p <= ref + band]
    else:
        inside = [(p, s) for p, s in levels_ if p >= ref - band]
    return sum((s for _, s in inside), Decimal(0)), sum((p * s for p, s in inside), Decimal(0))


def fill_cost(asks: list[Level], usd: Decimal) -> tuple[Decimal, Decimal] | None:
    """Buy $usd walking asks from best. Returns (avg_price, slippage_cents) or None if the book runs out."""
    remaining = _dec(usd)
    shares = Decimal(0)
    for p, s in sorted(asks):
        take = min(remaining, p * s)
        shares += take / p
        remaining -= take
        if remaining <= 0:
            avg = (_dec(usd) / shares).quantize(PRECISION)
            return avg, ((avg - best_ask(asks)) * CENTS).quantize(PRECISION)
    return None


def fillable_usd(asks: list[Level], max_slippage_cents: Decimal) -> Decimal | None:
    """Largest $ amount whose average fill price stays within max_slippage_cents of the best ask."""
    if not asks:
        return None
    limit = best_ask(asks) + _dec(max_slippage_cents) / CENTS
    cost = shares = Decimal(0)
    for p, s in sorted(asks):
        if (cost + p * s) / (shares + s) <= limit:
            cost += p * s
            shares += s
        else:
            x = (limit * shares - cost) / (p - limit)  # partial shares so avg == limit exactly
            return (cost + p * x).quantize(USD_PRECISION)
    return cost.quantize(USD_PRECISION)


def taker_fee_per_share(rate: Decimal, exponent, p: Decimal) -> Decimal:
    return _dec(rate) * (p * (1 - p)) ** _dec(exponent)


def _f(x) -> float | None:
    return None if x is None else float(x)


def book_metrics(
    yes_book: dict | None,
    no_book: dict | None,
    fee_rate: float | None,
    fee_exponent: float | None,
    bet_sizes: list[int],
    max_slippage_cents: float,
) -> dict:
    notes: list[str] = []
    out: dict = {
        "book_ts": None,
        "best_bid": None,
        "best_ask": None,
        "mid": None,
        "spread_cents": None,
        "bid_depth_shares_2c": None,
        "ask_depth_shares_2c": None,
        "ask_depth_usd_2c": None,
    }
    for n in bet_sizes:
        out[f"fill_cost_{n}_avg_price"] = None
        out[f"fill_cost_{n}_slippage_cents"] = None
    out.update(
        fillable_usd_at_max_slippage=None,
        taker_fee_at_mid_per_share=None,
        round_trip_cost_cents=None,
        entry_cost_cents=None,
        no_best_ask=None,
        no_fillable_usd_at_max_slippage=None,
        book_empty_side=False,
        fee_exponent_unexpected=fee_exponent not in (None, 1),
        notes=notes,
    )
    slip = _dec(max_slippage_cents)

    if no_book is not None:
        no_asks = levels(no_book.get("asks"))
        out["no_best_ask"] = _f(best_ask(no_asks))
        out["no_fillable_usd_at_max_slippage"] = _f(fillable_usd(no_asks, slip))

    if yes_book is None:
        notes.append("no book")
        return out

    bids, asks = levels(yes_book.get("bids")), levels(yes_book.get("asks"))
    bb, ba = best_bid(bids), best_ask(asks)
    out["book_ts"] = yes_book.get("timestamp")
    out["best_bid"], out["best_ask"] = _f(bb), _f(ba)
    out["book_empty_side"] = bb is None or ba is None

    if bb is not None:
        out["bid_depth_shares_2c"] = _f(depth_within(bids, bb, Decimal(2), "bid")[0])
    if ba is not None:
        shares, usd = depth_within(asks, ba, Decimal(2), "ask")
        out["ask_depth_shares_2c"], out["ask_depth_usd_2c"] = _f(shares), _f(usd)
        for n in bet_sizes:
            filled = fill_cost(asks, Decimal(n))
            if filled is None:
                notes.append(f"insufficient depth for ${n}")
                continue
            out[f"fill_cost_{n}_avg_price"], out[f"fill_cost_{n}_slippage_cents"] = map(_f, filled)
        out["fillable_usd_at_max_slippage"] = _f(fillable_usd(asks, slip))

    if bb is None or ba is None:
        return out

    mid = (bb + ba) / 2
    spread_cents = (ba - bb) * CENTS
    out["mid"], out["spread_cents"] = _f(mid), _f(spread_cents)
    if fee_rate is None:
        return out
    fee = taker_fee_per_share(_dec(fee_rate), fee_exponent if fee_exponent is not None else 1, mid)
    out["taker_fee_at_mid_per_share"] = _f(fee)
    out["round_trip_cost_cents"] = _f(spread_cents + 2 * fee * CENTS)
    out["entry_cost_cents"] = _f(spread_cents / 2 + fee * CENTS)
    return out

import json
from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class MarketRow:
    market_id: str | None = None
    condition_id: str | None = None
    slug: str | None = None
    question: str | None = None
    group_item_title: str | None = None
    event_id: str | None = None
    event_slug: str | None = None
    event_title: str | None = None
    series_slug: str | None = None
    neg_risk: bool | None = None
    tags: list[str] = field(default_factory=list)
    start_date: datetime | None = None
    end_date: datetime | None = None
    created_at: datetime | None = None
    volume_24h: float | None = None
    volume_1wk: float | None = None
    volume_total: float | None = None
    liquidity: float | None = None
    gamma_best_bid: float | None = None
    gamma_best_ask: float | None = None
    gamma_spread: float | None = None
    last_trade_price: float | None = None
    outcomes: list[str] = field(default_factory=list)
    primary_outcome: str | None = None
    outcome_prices: list[float] = field(default_factory=list)
    token_ids: list[str] = field(default_factory=list)
    tick_size: float | None = None
    min_order_size: float | None = None
    fees_enabled: bool | None = None
    fee_rate: float | None = None
    fee_exponent: float | None = None
    rewards_min_size: float | None = None
    rewards_max_spread: float | None = None
    enable_order_book: bool | None = None
    accepting_orders: bool | None = None
    resolution_source: str | None = None
    description: str | None = None
    notes: list[str] = field(default_factory=list)


def _json_list(raw: dict, key: str, notes: list[str]) -> list:
    value = raw.get(key)
    if value is None:
        return []
    if isinstance(value, list):
        return value
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        notes.append(f"bad {key}")
        return []
    if not isinstance(parsed, list):
        notes.append(f"bad {key}")
        return []
    return parsed


def _num(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _date(value) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt


def _tag_slugs(tags) -> list[str]:
    return [str(t["slug"]).lower() for t in tags or [] if isinstance(t, dict) and t.get("slug")]


def parse_market(raw: dict) -> MarketRow:
    notes: list[str] = []
    outcomes = [str(o) for o in _json_list(raw, "outcomes", notes)]
    token_ids = [str(t) for t in _json_list(raw, "clobTokenIds", notes)]
    prices = [_num(p) for p in _json_list(raw, "outcomePrices", notes)]

    events = raw.get("events") or []
    event = events[0] if events and isinstance(events[0], dict) else {}
    if not event:
        notes.append("no events")

    tags = _tag_slugs(raw.get("tags")) or _tag_slugs(event.get("tags"))

    schedule = raw.get("feeSchedule") or {}
    if schedule.get("rate") is not None:
        fee_rate = _num(schedule["rate"])
    elif raw.get("feesEnabled") is False:
        fee_rate = 0.0
    else:
        fee_rate = None
        notes.append("fee rate unknown")
    fee_exponent = _num(schedule.get("exponent")) if schedule.get("exponent") is not None else 1

    end_date = _date(raw.get("endDate"))
    if end_date is None:
        notes.append("no end date")

    return MarketRow(
        market_id=raw.get("id"),
        condition_id=raw.get("conditionId"),
        slug=raw.get("slug"),
        question=raw.get("question"),
        group_item_title=raw.get("groupItemTitle"),
        event_id=str(event["id"]) if event.get("id") is not None else None,
        event_slug=event.get("slug"),
        event_title=event.get("title"),
        series_slug=event.get("seriesSlug"),
        neg_risk=raw.get("negRisk"),
        tags=tags,
        start_date=_date(raw.get("startDate")),
        end_date=end_date,
        created_at=_date(raw.get("createdAt")),
        volume_24h=_num(raw.get("volume24hr")),
        volume_1wk=_num(raw.get("volume1wk")),
        volume_total=_num(raw.get("volumeNum")),
        liquidity=_num(raw.get("liquidityNum")),
        gamma_best_bid=_num(raw.get("bestBid")),
        gamma_best_ask=_num(raw.get("bestAsk")),
        gamma_spread=_num(raw.get("spread")),
        last_trade_price=_num(raw.get("lastTradePrice")),
        outcomes=outcomes,
        primary_outcome=outcomes[0] if outcomes else None,
        outcome_prices=prices,
        token_ids=token_ids,
        tick_size=_num(raw.get("orderPriceMinTickSize")),
        min_order_size=_num(raw.get("orderMinSize")),
        fees_enabled=raw.get("feesEnabled"),
        fee_rate=fee_rate,
        fee_exponent=fee_exponent,
        rewards_min_size=_num(raw.get("rewardsMinSize")),
        rewards_max_spread=_num(raw.get("rewardsMaxSpread")),
        enable_order_book=raw.get("enableOrderBook"),
        accepting_orders=raw.get("acceptingOrders"),
        resolution_source=raw.get("resolutionSource"),
        description=raw.get("description"),
        notes=notes,
    )


def orderbook_ok(row: MarketRow) -> bool:
    return bool(row.enable_order_book and row.accepting_orders)

from datetime import datetime

from pmscan.parse import MarketRow, orderbook_ok


def hours_to_end(end_date: datetime | None, scan_time: datetime) -> float | None:
    if end_date is None:
        return None
    return (end_date - scan_time).total_seconds() / 3600


def passes_prefilter(row: MarketRow, scan_time: datetime, cfg: dict) -> bool:
    pf = cfg["prefilter"]
    active = (row.volume_24h or 0) >= pf["min_volume_24h"] or (row.liquidity or 0) >= pf["min_liquidity"]
    return orderbook_ok(row) and active and row.end_date is not None and row.end_date > scan_time


def fits_bankroll(m: dict, cfg: dict) -> bool:
    fit = cfg["fit"]
    spread, fillable, hours = m.get("spread_cents"), m.get("fillable_usd_at_max_slippage"), m.get("hours_to_end")
    mid = m.get("mid")
    if not m.get("passed_prefilter") or m.get("book_empty_side") or None in (spread, fillable, hours, mid):
        return False
    return (
        fit["min_mid"] <= mid <= fit["max_mid"]
        and spread <= fit["max_spread_cents"]
        and fillable >= fit["min_fillable_usd"]
        and fit["min_hours_to_end"] <= hours <= fit["max_days_to_end"] * 24
    )

"""Diagnostics printed below the verdict in summary.md. None of them feed the verdict.

They answer questions the verdict alone can't: how much the result depends on the assumed cost, where the real
spread sits, whether the probabilities are calibrated, and whether the harness can make money from noise.
"""

import json
import math
import random
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

from pmscan.metrics import best_ask, best_bid, levels
from pmscan.weather.backtest import Day, Scored, _winner_c, brier_rows, place_bets, score_days
from pmscan.weather.rule import ADDED_COST, cost_per_share, settle
from pmscan.weather.summary import _grouped, _num, _usd, brier, cluster_range, stats, week_of

CURVE_COSTS = (0.0, 0.01, 0.02, 0.03, 0.04, 0.06, 0.08, 0.10)
BANDS = ((0.05, 0.10, "5-10c"), (0.10, 0.20, "10-20c"), (0.20, 0.50, "20-50c"), (0.50, 0.95, "50-95c"))
CHEAP = 0.10
LOG_CLIP = 1e-6


def band_of(mid: float) -> str | None:
    for lo, hi, label in BANDS:
        if lo <= mid < hi or (hi == BANDS[-1][1] and mid == hi):
            return label
    return None


# ---- cost (F1) ----

def profit_curve(scored: list[Scored], costs: Iterable[float] = CURVE_COSTS) -> list[dict]:
    """Bets and profit per bet at each added cost, picks redone each time."""
    out = []
    for c in costs:
        s = stats(place_bets(scored, c))
        out.append({"added": c, "bets": s["bets"], "profit_per_bet": s["profit_per_bet"] if s["bets"] else None})
    return out


def break_even(curve: list[dict]) -> float | None:
    """Added cost where profit per bet first crosses zero, by linear interpolation. None if it never does."""
    pts = [(r["added"], r["profit_per_bet"]) for r in curve if r["profit_per_bet"] is not None]
    for (c0, p0), (c1, p1) in zip(pts, pts[1:]):
        if p0 > 0 >= p1:
            return c0 + (c1 - c0) * p0 / (p0 - p1)
    return None


def by_mid_band(bets: list[dict]) -> list[dict]:
    out = []
    for _, _, label in BANDS:
        s = stats([b for b in bets if band_of(b["mid"]) == label])
        out.append({"band": label, "bets": s["bets"], "profit_per_bet": s["profit_per_bet"] if s["bets"] else None})
    return out


def cheap_bound(bets: list[dict]) -> dict:
    """Bets with mid under 10c, priced at the most the ask could have been: ask = 2·mid − bid, and bid ≥ 0."""
    cheap = [b for b in bets if b["mid"] < CHEAP]
    bound = [settle(cost_per_share(2 * b["mid"], 0.0), b["won"]) for b in cheap]
    return {
        "bets": len(cheap),
        "profit_per_bet": stats(cheap)["profit_per_bet"] if cheap else None,
        "bound_profit_per_bet": float(np.mean(bound)) if bound else None,
    }


def _book_quote(book: dict) -> tuple[float, float, bool] | None:
    """(mid, ask - mid, no bids) the way Polymarket's midpoint counts it: no bids is a bid of 0."""
    bids, asks = levels(book.get("bids")), levels(book.get("asks"))
    ask = best_ask(asks)
    if ask is None:
        return None
    bid = best_bid(bids)
    mid = (float(bid or 0) + float(ask)) / 2
    return mid, float(ask) - mid, bid is None


def spread_by_band(book_paths: Iterable[Path], parquet_paths: Iterable[Path] = ()) -> list[dict]:
    """ask − mid and the share of books with no bids, by mid band, from saved live books.

    book_paths: jsonl files where each line is a list of books (what `check` saves under data/cache/checks/).
    parquet_paths: scanner markets.parquet files; only weather-daily-temp rows are used."""
    quotes = []
    for p in book_paths:
        for line in Path(p).read_text(encoding="utf-8").splitlines():
            if line.strip():
                quotes += [q for q in map(_book_quote, json.loads(line)) if q]
    for p in parquet_paths:
        df = pd.read_parquet(p, columns=["category", "best_bid", "best_ask"])
        df = df[(df["category"] == "weather-daily-temp") & df["best_ask"].notna()]
        for bid, ask in zip(df["best_bid"], df["best_ask"]):
            no_bid = bid is None or (isinstance(bid, float) and math.isnan(bid))
            mid = ((0.0 if no_bid else float(bid)) + float(ask)) / 2
            quotes.append((mid, float(ask) - mid, no_bid))
    out = []
    for _, _, label in BANDS:
        qs = [q for q in quotes if band_of(q[0]) == label]
        gaps = [q[1] for q in qs]
        out.append({
            "band": label,
            "books": len(qs),
            "median": float(np.median(gaps)) if gaps else None,
            "p90": float(np.percentile(gaps, 90)) if gaps else None,
            "no_bid_share": sum(q[2] for q in qs) / len(qs) if qs else None,
        })
    return out


def _c(x: float | None) -> str:
    return "n/a" if x is None else f"{x * 100:.1f}c"


def _share(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.0%}"


def cost_lines(scored: list[Scored], bets: list[dict], spreads: list[dict] | None) -> list[str]:
    curve = profit_curve(scored)
    be = break_even(curve)
    if be is not None:
        be_text = f"Profit per bet crosses zero at about **{be * 100:.1f}c** added cost."
    elif curve and curve[0]["profit_per_bet"] is not None and curve[0]["profit_per_bet"] <= 0:
        be_text = "Profit per bet is zero or negative even with no added cost."
    else:
        be_text = f"Profit per bet doesn't reach zero by {CURVE_COSTS[-1] * 100:.0f}c added cost (or there are no bets)."
    lines = [
        "### Cost: how much does the answer depend on the assumed 2c?",
        "",
        "The verdict assumes mid + 2c (and 4c as the stress case). Past prices are mids, and the rule's "
        "largest-edge pick is drawn to buckets where the mid sits furthest below the real ask. " + be_text,
        "",
        "| added cost | bets | profit per bet |",
        "|---|---|---|",
        *[f"| {r['added'] * 100:.0f}c | {r['bets']} | {_usd(r['profit_per_bet'])} |" for r in curve],
        "",
    ]
    if spreads and any(r["books"] for r in spreads):
        lines += [
            "Where the real cost sits: ask minus mid in saved live books, by mid band (no bids counts as a bid of 0, "
            "like the historical mids).",
            "",
            "| mid band | books | median ask − mid | 90th pct | no bids |",
            "|---|---|---|---|---|",
            *[f"| {r['band']} | {r['books']} | {_c(r['median'])} | {_c(r['p90'])} | {_share(r['no_bid_share'])} |"
              for r in spreads],
            "",
        ]
    else:
        lines += ["Where the real cost sits: no saved books found (run `pmscan check` or `pmscan scan` to collect some).", ""]
    cb = cheap_bound(bets)
    lines += [
        f"By mid band, at {ADDED_COST * 100:.0f}c:",
        "",
        "| mid band | bets | profit per bet |",
        "|---|---|---|",
        *[f"| {r['band']} | {r['bets']} | {_usd(r['profit_per_bet'])} |" for r in by_mid_band(bets)],
        "",
        f"Bound for cheap picks: {cb['bets']} bets had a mid under 10c. Profit per bet {_usd(cb['profit_per_bet'])} "
        f"as assumed; {_usd(cb['bound_profit_per_bet'])} if each had cost 2 × mid + fee, the most the ask could "
        "have been (ask = 2·mid − bid, bid ≥ 0).",
        "",
    ]
    return lines


# ---- scores (F6, F9) ----

def _winners(rows: list[dict]) -> list[dict]:
    """The winning bucket's row for each city-day."""
    return [r for r in rows if r["won"]]


def _neg_log(p: float) -> float:
    return -math.log(max(p, LOG_CLIP))


def log_score(rows: list[dict]) -> tuple[float, float]:
    """Mean -ln(probability given to the bucket that won), ours and the market's. Lower is better."""
    w = _winners(rows)
    if not w:
        return math.nan, math.nan
    return float(np.mean([_neg_log(r["prob"]) for r in w])), float(np.mean([_neg_log(r["market"]) for r in w]))


def paired_score_range(rows: list[dict]) -> dict[str, tuple[float, float, float]]:
    """Ours minus the market's, for Brier (per bucket) and log score (per city-day), with a 95% range that
    resamples whole weeks. Below zero means ours was better."""
    if not rows:
        return {"brier": (math.nan,) * 3, "log": (math.nan,) * 3}
    b = [(r["prob"] - r["won"]) ** 2 - (r["market"] - r["won"]) ** 2 for r in rows]
    w = _winners(rows)
    lg = [_neg_log(r["prob"]) - _neg_log(r["market"]) for r in w]
    return {
        "brier": (float(np.mean(b)), *cluster_range([week_of(r["target"]) for r in rows], b)),
        "log": (float(np.mean(lg)), *cluster_range([week_of(r["target"]) for r in w], lg)),
    }


CAL_EDGES = (0.0, 0.05, 0.10, 0.20, 0.30, 0.40, 0.50, 0.60, 0.70, 0.80, 0.90, 1.0)


def calibration(rows: list[dict], field: str) -> list[dict]:
    """Per probability bin: buckets in it, mean predicted probability, and how often those buckets won."""
    out = []
    for i, (lo, hi) in enumerate(zip(CAL_EDGES, CAL_EDGES[1:])):
        last = i == len(CAL_EDGES) - 2
        inside = [r for r in rows if lo <= r[field] < hi or (last and r[field] == hi)]
        out.append({
            "bin": f"{lo:.0%}-{hi:.0%}",
            "n": len(inside),
            "predicted": float(np.mean([r[field] for r in inside])) if inside else None,
            "observed": float(np.mean([r["won"] for r in inside])) if inside else None,
        })
    return out


def _p(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.1%}"


def _f4(x: float) -> str:
    return "n/a" if x != x else f"{x:+.4f}" if x < 0 else f"{x:.4f}"


def score_lines(rows: list[dict]) -> list[str]:
    ours, market = log_score(rows)
    paired = paired_score_range(rows)
    cal_ours, cal_market = calibration(rows, "prob"), calibration(rows, "market")
    return [
        "### Accuracy: calibration and log score",
        "",
        f"Log score (mean -ln of the probability given to the bucket that won, lower is better): ours "
        f"{_f4(ours)}, market {_f4(market)}.",
        "",
        "Ours minus the market's, 95% range resampling whole weeks (below zero means ours was better):",
        "",
        "| score | ours − market | 95% range |",
        "|---|---|---|",
        *[f"| {name} | {_f4(m)} | {_f4(lo)} to {_f4(hi)} |" for name, (m, lo, hi) in
          (("Brier (per bucket)", paired["brier"]), ("log score (per city-day)", paired["log"]))],
        "",
        "Calibration: when a bucket was given about this probability, how often did it win?",
        "",
        "| probability | ours: buckets | ours: predicted | ours: won | market: buckets | market: predicted | market: won |",
        "|---|---|---|---|---|---|---|",
        *[f"| {a['bin']} | {a['n']:,} | {_p(a['predicted'])} | {_p(a['observed'])} | {b['n']:,} | {_p(b['predicted'])} "
          f"| {_p(b['observed'])} |" for a, b in zip(cal_ours, cal_market)],
        "",
    ]


# ---- fit health (F10) ----

N_PAST_BANDS = ((30, 60, "30-59"), (60, 120, "60-119"), (120, 10**9, "120+"))
Z_LIMIT = 4.0


def n_past_band(n: int) -> str:
    return next(label for lo, hi, label in N_PAST_BANDS if lo <= n < hi) if n >= N_PAST_BANDS[0][0] else f"<{N_PAST_BANDS[0][0]}"


def winner_z(s: Scored) -> float:
    """How many sigmas the winning bucket sat from the model's mean: its midpoint, or its finite edge if open-ended."""
    lo, hi = _winner_c(s.day.cd)
    x = (lo + hi) / 2 if math.isfinite(lo) and math.isfinite(hi) else lo if math.isfinite(lo) else hi
    return (x - (s.day.high_c + s.bias)) / s.sigma


def fit_lines(scored: list[Scored], bets: list[dict], rows: list[dict], limit: int = 20) -> list[str]:
    far = sorted(((winner_z(s), s) for s in scored), key=lambda t: -abs(t[0]))
    far = [(z, s) for z, s in far if abs(z) > Z_LIMIT]
    lines = [
        "### Fit health",
        "",
        f"Of {len(scored):,} fits: {sum(not s.converged for s in scored):,} didn't converge, "
        f"{sum(s.at_bound for s in scored):,} ended on a bound (bias ±10 °C, sigma 0.5 or 10 °C). "
        f"{len(far):,} days had a winner more than {Z_LIMIT:.0f} sigma from the model's mean"
        + (" (largest first):" if far else "."),
        "",
    ]
    if far:
        lines += [
            "| city-day | forecast high °C | bias | sigma | winner | z |",
            "|---|---|---|---|---|---|",
            *[f"| {s.day.cd.slug} | {s.day.high_c:.1f} | {s.bias:+.2f} | {s.sigma:.2f} | "
              f"{next(b.label for b in s.day.cd.buckets if b.won)} | {z:+.1f} |" for z, s in far[:limit]],
            "",
        ]
    lines += [
        "By how many past days the fit had:",
        "",
        "| past days | bets | win rate | profit | profit/bet | Brier ours | Brier market |",
        "|---|---|---|---|---|---|---|",
        *_grouped(bets, rows, lambda r: n_past_band(r["n_past"])),
        "",
    ]
    return lines


# ---- placebo (F9) ----

def placebo_days(days: list[Day], seed: int = 0) -> list[Day]:
    """The same city-days with each forecast high moved to another date of the same series and station. Prices,
    outcomes and timing stay put, so any edge left is something the harness manufactured."""
    groups: dict[tuple, list[int]] = defaultdict(list)
    for i, d in enumerate(days):
        groups[(d.cd.series, d.station.code)].append(i)
    rng = random.Random(seed)
    out = list(days)
    for key in sorted(groups):
        idx = sorted(groups[key], key=lambda i: days[i].cd.target)
        highs = [days[i].high_c for i in idx]
        rng.shuffle(highs)
        for i, h in zip(idx, highs):
            out[i] = replace(days[i], high_c=h)
    return out


def placebo(days: list[Day], seed: int = 0) -> dict:
    scored, _ = score_days(placebo_days(days, seed))
    bets = place_bets(scored, ADDED_COST)
    rows = brier_rows(scored)
    s = stats(bets)
    ours, market = brier(rows)
    log_ours, log_market = log_score(rows)
    return {"bets": s["bets"], "profit_per_bet": s["profit_per_bet"] if s["bets"] else None,
            "brier": ours, "brier_market": market, "log": log_ours, "log_market": log_market}


def placebo_lines(days: list[Day]) -> list[str]:
    p = placebo(days)
    return [
        "### Placebo (forecasts shuffled; should lose about the cost)",
        "",
        "Each city's forecast highs are shuffled across its dates (seed 0) and everything is refitted and rerun. "
        "The forecasts now carry no information, so this should lose roughly the added cost per share and score "
        "worse than the market. If it makes money, the harness is manufacturing profit (stale or optimistic prices).",
        "",
        "| | bets | profit per bet | Brier ours / market | log score ours / market |",
        "|---|---|---|---|---|",
        f"| placebo | {p['bets']} | {_usd(p['profit_per_bet'])} | {_num(p['brier'])} / {_num(p['brier_market'])} "
        f"| {_num(p['log'])} / {_num(p['log_market'])} |",
        "",
    ]


# ---- breakdowns (F4, F7, F16) ----

BREAKDOWNS = (
    ("run_used", "Forecast run used", "Fallback runs are 6h or 12h older than the rule's first choice."),
    ("unit", "Unit", "°F cities have 2-degree buckets, °C cities 1-degree buckets."),
    ("source", "Resolution source", "nws-cli days follow local standard time, an hour off our day window in DST."),
    ("cycle", "ECMWF model cycle", "Open-Meteo says IFS runs from 2026-05-12 06Z use cycle 50R1; the fit pools both."),
)


def breakdown_lines(bets: list[dict], rows: list[dict]) -> list[str]:
    lines = ["### Breakdowns", "", "Descriptive only; small groups swing a lot.", ""]
    for key, title, note in BREAKDOWNS:
        lines += [
            f"{title}. {note}",
            "",
            f"| {key.replace('_', ' ')} | bets | win rate | profit | profit/bet | Brier ours | Brier market |",
            "|---|---|---|---|---|---|---|",
            *_grouped(bets, rows, lambda r, k=key: r[k]),
            "",
        ]
    return lines


# ---- engines on a common sample (F4, F17) ----

def engine_rows(days: list[Day]) -> tuple[list[dict], list[dict]]:
    scored, _ = score_days(days)
    return place_bets(scored, ADDED_COST), brier_rows(scored)


def paired_log_range(rows_a: list[dict], rows_b: list[dict]) -> tuple[float, float, float]:
    """Mean of (b's log score - a's) over the city-days both scored, with a week-block 95% range."""
    a = {r["slug"]: r for r in _winners(rows_a)}
    pairs = [(r["target"], _neg_log(r["prob"]) - _neg_log(a[r["slug"]]["prob"])) for r in _winners(rows_b)
             if r["slug"] in a]
    if not pairs:
        return math.nan, math.nan, math.nan
    diffs = [d for _, d in pairs]
    return (float(np.mean(diffs)), *cluster_range([week_of(t) for t, _ in pairs], diffs))


def lag_lines(same: dict[str, list[Day]], base: str, lagged: str) -> list[str]:
    results = {name: engine_rows(days) for name, days in same.items()}
    n_days = len(same[base])
    table = []
    for name in (base, lagged):
        bets, rows = results[name]
        s = stats(bets)
        ours, market = brier(rows)
        log_ours, log_market = log_score(rows)
        table.append(f"| {name} | {len({r['slug'] for r in rows}):,} | {s['bets']} | "
                     f"{_usd(s['profit_per_bet'] if s['bets'] else None)} | {_num(ours)} / {_num(market)} | "
                     f"{_num(log_ours)} / {_num(log_market)} |")
    m, lo, hi = paired_log_range(results[base][1], results[lagged][1])
    return [
        "### Same rule with a run ~24h older",
        "",
        "For each target day, the run the rule used for the day before (already cached, no downloads). Both rows use "
        f"the same {n_days:,} city-days, so warm-up, fit history and test days match. If the older run does about as "
        "well, the result doesn't hinge on the 8h run lead being just enough.",
        "",
        "| forecast | test days | bets | profit per bet | Brier ours / market | log score ours / market |",
        "|---|---|---|---|---|---|",
        *table,
        "",
        f"Log score, older run minus the rule's run, per city-day: {_f4(m)} (95% range resampling whole weeks "
        f"{_f4(lo)} to {_f4(hi)}). Above zero means the older run was worse, as it should be.",
        "",
    ]

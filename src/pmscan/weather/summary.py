"""Backtest numbers, the verdict (spec table, verbatim logic) and summary.md."""

import math
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

from pmscan.weather.rule import ADDED_COST, ADDED_COST_ALT, MIN_EDGE, MIN_PAST_DAYS, STAKE

DRAWS = 10_000
SEED = 0

MEANING = {
    "Promising": "Profit was positive, the 95% range stays above zero, and it is still positive at 4c cost. "
    "Next step from the spec: paper trade it live with `pmscan check` before any money.",
    "Unclear": "Profit was positive, but either the 95% range includes zero (it could be luck) or it doesn't "
    "survive 4c cost. Spec says: paper trade only, no money.",
    "Dead": "The forecasts did not beat the market's prices after costs. Spec says: don't tune the rule and "
    "rerun. A new idea gets its own written rule and is judged only on dates after it was written.",
}


def stats(bets: list[dict]) -> dict:
    n = len(bets)
    wins = sum(bool(b["won"]) for b in bets)
    profit = float(sum(b["profit"] for b in bets))
    return {
        "bets": n,
        "wins": wins,
        "win_rate": wins / n if n else None,
        "profit": profit,
        "profit_per_bet": profit / n if n else 0.0,
    }


def bootstrap_range(bets: list[dict], draws: int = DRAWS, seed: int = SEED) -> tuple[float, float]:
    """95% range of profit per bet, resampling whole target dates (cities on one date move together)."""
    if not bets:
        return math.nan, math.nan
    by_date: dict = defaultdict(lambda: [0.0, 0])
    for b in bets:
        by_date[b["target"]][0] += b["profit"]
        by_date[b["target"]][1] += 1
    profit, count = (np.array(col) for col in zip(*by_date.values()))
    idx = np.random.default_rng(seed).integers(0, len(profit), size=(draws, len(profit)))
    ratio = profit[idx].sum(axis=1) / count[idx].sum(axis=1)
    return float(np.percentile(ratio, 2.5)), float(np.percentile(ratio, 97.5))


def brier(rows: list[dict]) -> tuple[float, float]:
    if not rows:
        return math.nan, math.nan
    ours = np.mean([(r["prob"] - r["won"]) ** 2 for r in rows])
    market = np.mean([(r["market"] - r["won"]) ** 2 for r in rows])
    return float(ours), float(market)


def verdict(profit: float, lo: float, profit_4c: float) -> str:
    """Spec table: range above zero and positive at 4c -> Promising; profit positive otherwise -> Unclear;
    profit zero or negative (including no bets) -> Dead."""
    if profit <= 0:
        return "Dead"
    if lo > 0 and profit_4c > 0:
        return "Promising"
    return "Unclear"


def _usd(x: float | None) -> str:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "n/a"
    return f"-${-x:,.2f}" if x < 0 else f"${x:,.2f}"


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.0%}"


def _num(x: float) -> str:
    return "n/a" if math.isnan(x) else f"{x:.4f}"


def _grouped(bets: list[dict], rows: list[dict], key) -> list[str]:
    groups = sorted({key(b) for b in bets} | {key(r) for r in rows})
    out = []
    for g in groups:
        s = stats([b for b in bets if key(b) == g])
        ours, market = brier([r for r in rows if key(r) == g])
        out.append(
            f"| {g} | {s['bets']} | {_pct(s['win_rate'])} | {_usd(s['profit'])} | {_usd(s['profit_per_bet'] if s['bets'] else None)} "
            f"| {_num(ours)} | {_num(market)} |"
        )
    return out


def write_summary(out_dir: Path, bets: list[dict], bets_4c: list[dict], rows: list[dict],
                  funnel: list[tuple[str, int]], meta: dict) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    s, s4 = stats(bets), stats(bets_4c)
    lo, hi = bootstrap_range(bets)
    ours, market = brier(rows)
    v = verdict(s["profit"], lo, s4["profit"])
    dates = sorted({r["target"] for r in rows})
    span = f"{dates[0]} to {dates[-1]}" if dates else "none"
    better = "ours" if ours < market else "the market's"

    lines = [
        "# Weather edge test: backtest",
        "",
        f"Generated {meta.get('generated', '')}. Test days: {span} ({len(dates)} dates).",
        "",
        f"## Verdict: **{v}**",
        "",
        MEANING[v],
        "",
        "| | |",
        "|---|---|",
        f"| bets (${STAKE:.0f} each) | {s['bets']} |",
        f"| win rate | {_pct(s['win_rate'])} |",
        f"| profit | {_usd(s['profit'])} |",
        f"| profit per bet | {_usd(s['profit_per_bet'] if s['bets'] else None)} |",
        f"| 95% range, profit per bet (whole dates resampled) | {_usd(lo)} to {_usd(hi)} |",
        f"| profit at {ADDED_COST_ALT * 100:.0f}c added cost (picks redone) | {_usd(s4['profit'])} on {s4['bets']} bets |",
        f"| accuracy (Brier, lower is better): ours / market | {_num(ours)} / {_num(market)} |",
        "",
        "Plain words:",
        f"- Profit per bet is the average gain or loss on one ${STAKE:.0f} bet, after the assumed costs.",
        "- The 95% range is how far that average could move by luck. If it includes zero, the result could be noise.",
        f"- Brier measures how close the probabilities were to what happened (0 is perfect). Here {better} were closer.",
        "",
        "## How much data",
        "",
        "| step | city-days |",
        "|---|---|",
        *[f"| {label} | {n:,} |" for label, n in funnel],
        "",
        "## By month",
        "",
        "Early markets may have been less competitive, so check whether any profit is only in the early months.",
        "",
        "| month | bets | win rate | profit | profit/bet | Brier ours | Brier market |",
        "|---|---|---|---|---|---|---|",
        *_grouped(bets, rows, lambda r: str(r["target"])[:7]),
        "",
        "## By city",
        "",
        "| series | bets | win rate | profit | profit/bet | Brier ours | Brier market |",
        "|---|---|---|---|---|---|---|",
        *_grouped(bets, rows, lambda r: r["series"]),
        "",
        "## The rule (fixed before any results)",
        "",
        "- Entry 18:00 city-local the day before. Forecast: latest ECMWF IFS 0.25 run started 8h+ before entry "
        "(6h/12h earlier run if missing). Daily high = max hourly temperature over the local day.",
        f"- True high ~ normal(forecast + bias, sigma). Bias and sigma fitted per city and station by maximum likelihood "
        f"on which bucket won, only days resolved before entry, at least {MIN_PAST_DAYS} of them. Sigma floor 0.5 °C.",
        "- Price: last hourly point at or before entry (a mid). City-day skipped if bucket mids sum outside 0.90-1.10.",
        f"- Cost: mid + {ADDED_COST * 100:.0f}c + taker fee (rate 0.01) at that price. Bet the one bucket with the "
        f"largest probability minus cost if that is at least {MIN_EDGE * 100:.0f}c and the mid is 5-95c. ${STAKE:.0f} stake.",
        "- Market accuracy uses mids scaled to sum to 1. The range resamples whole dates 10,000 times (seed 0).",
        "",
        "## Limits",
        "",
        "- Past prices are hourly mids, not prices you could have bought at, and past depth is unknown. "
        "Only `pmscan check` against live books tests that.",
        "- About eight months (April to December 2026), so no winter test.",
        "- A backtest profit is not money that would have been made.",
        "- Open-Meteo's free tier is for non-commercial use. Recheck its terms before trading on it.",
        "",
        "Files: `bets.csv`, `bets_4c.csv`, `buckets.csv` in this folder.",
    ]
    path = out_dir / "summary.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    pd.DataFrame(bets).to_csv(out_dir / "bets.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(bets_4c).to_csv(out_dir / "bets_4c.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(rows).to_csv(out_dir / "buckets.csv", index=False, encoding="utf-8-sig")
    return path

"""Backtest numbers, the verdict (spec table, verbatim logic) and summary.md."""

import math
from collections import defaultdict
from datetime import date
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


def cluster_range(keys: list, values: list[float], draws: int = DRAWS, seed: int = SEED) -> tuple[float, float]:
    """95% percentile range of sum(values) / count, resampling whole clusters (one per distinct key). Clusters are
    sorted by key first, so the range doesn't depend on the order the values come in."""
    if not values:
        return math.nan, math.nan
    by_key: dict = defaultdict(lambda: [0.0, 0])
    for k, v in zip(keys, values):
        by_key[k][0] += v
        by_key[k][1] += 1
    total, count = (np.array(col) for col in zip(*(by_key[k] for k in sorted(by_key))))
    idx = np.random.default_rng(seed).integers(0, len(total), size=(draws, len(total)))
    ratio = total[idx].sum(axis=1) / count[idx].sum(axis=1)
    return float(np.percentile(ratio, 2.5)), float(np.percentile(ratio, 97.5))


def _as_date(x) -> date:
    return x if isinstance(x, date) else date.fromisoformat(str(x)[:10])


def week_of(target) -> tuple[int, int]:
    """ISO (year, week) of a target date."""
    return tuple(_as_date(target).isocalendar())[:2]


def bootstrap_range(bets: list[dict], draws: int = DRAWS, seed: int = SEED) -> tuple[float, float]:
    """95% range of profit per bet, resampling whole target dates (cities on one date move together)."""
    return cluster_range([b["target"] for b in bets], [b["profit"] for b in bets], draws, seed)


def block_bootstrap_range(bets: list[dict], draws: int = DRAWS, seed: int = SEED) -> tuple[float, float]:
    """Same, resampling whole ISO weeks. Weather regimes last days, so neighbouring dates aren't independent and
    the date range is too narrow. Reported next to the spec's range; not used for the verdict."""
    return cluster_range([week_of(b["target"]) for b in bets], [b["profit"] for b in bets], draws, seed)


def brier(rows: list[dict]) -> tuple[float, float]:
    if not rows:
        return math.nan, math.nan
    ours = np.mean([(r["prob"] - r["won"]) ** 2 for r in rows])
    market = np.mean([(r["market"] - r["won"]) ** 2 for r in rows])
    return float(ours), float(market)


INCOMPLETE = "Incomplete data, no verdict"
RESULT_FILES = ("bets.csv", "bets_4c.csv", "buckets.csv")


def is_incomplete(missing: dict | None) -> bool:
    return bool(missing) and any(missing.values())


def headline(bets: list[dict], bets_4c: list[dict], missing: dict | None = None, allow_incomplete: bool = False) -> str:
    """The verdict, or INCOMPLETE when data is missing (unless allow_incomplete)."""
    if is_incomplete(missing) and not allow_incomplete:
        return INCOMPLETE
    lo, _ = bootstrap_range(bets)
    return verdict(stats(bets)["profit"], lo, stats(bets_4c)["profit"])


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


def _data_lines(funnel, coverage, missing, holes=None) -> list[str]:
    lines = [
        "## How much data",
        "",
        "| step | city-days |",
        "|---|---|",
        *[f"| {label} | {n:,} |" for label, n in funnel],
        "",
    ]
    if missing is not None:
        lines += [
            "Missing from the cache (any of these above zero means no verdict, unless `--allow-incomplete`):",
            "",
            "| missing | count |",
            "|---|---|",
            *[f"| {k} | {v:,} |" for k, v in missing.items()],
            "",
        ]
    if holes is not None:
        lines += [
            f"Price files with holes (for information; they don't hold back the verdict): "
            f"{holes.get('files with a bucket that has no history', 0):,} of {holes.get('files', 0):,} price files have "
            f"at least one bucket with no history at all ({holes.get('buckets with no history', 0):,} buckets). "
            "They are never refetched; past warm-up those days count as \"no price at entry\".",
            "",
        ]
    if coverage:
        lines += [
            "Coverage by target month. Forecasts download oldest first, so a partial cache loses the latest months.",
            "",
            "| month | city-days | forecast ok | prices ok |",
            "|---|---|---|---|",
            *[f"| {r['month']} | {r['city_days']:,} | {r['forecast_ok']:,} | {r['prices_ok']:,} |" for r in coverage],
            "",
        ]
    return lines


RULE_AND_LIMITS = [
    "## The rule (fixed before any results)",
    "",
    "- Entry 18:00 city-local the day before. Forecast: latest ECMWF IFS 0.25 run started 8h+ before entry "
    "(6h/12h earlier run if missing). Daily high = max hourly temperature over the local day.",
    f"- True high ~ normal(forecast + bias, sigma). Bias and sigma fitted per city and station by maximum likelihood "
    f"on which bucket won, only days resolved before entry, at least {MIN_PAST_DAYS} of them. Sigma floor 0.5 °C.",
    "- Price: last hourly point at or before entry (a mid). City-day skipped if bucket mids sum outside 0.90-1.10, "
    "or if its market had already closed at entry.",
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
]


def write_summary(out_dir: Path, bets: list[dict], bets_4c: list[dict], rows: list[dict],
                  funnel: list[tuple[str, int]], meta: dict, *, coverage: list[dict] | None = None,
                  missing: dict | None = None, holes: dict | None = None, allow_incomplete: bool = False,
                  diagnostics: list[str] | tuple = ()) -> Path:
    """summary.md plus the result CSVs. With data missing (and no allow_incomplete), the verdict and every result
    are held back, and old result CSVs are removed so they can't be mistaken for this run's."""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "summary.md"
    v = headline(bets, bets_4c, missing, allow_incomplete)
    dates = sorted({r["target"] for r in rows})
    span = f"{dates[0]} to {dates[-1]}" if dates else "none"
    lines = ["# Weather edge test: backtest", "", f"Generated {meta.get('generated', '')}. Test days: {span} ({len(dates)} dates).", ""]
    if meta.get("provenance"):
        lines += [*meta["provenance"], ""]

    if v == INCOMPLETE:
        funnel = [(k, n) for k, n in funnel if not k.startswith("bets at")]  # how many bets is a result too
        lines += [
            f"## Verdict: **{INCOMPLETE}**",
            "",
            "Some data the rule needs isn't in the cache, so this isn't the sample the rule was fixed for. Results "
            "are held back so a partial sample can't be read as the answer. Rerun `pmscan backtest` to retry the "
            "missing downloads. If something stays missing for good, `pmscan backtest --allow-incomplete` shows the "
            "results under a warning.",
            "",
            *_data_lines(funnel, coverage, missing, holes),
            *RULE_AND_LIMITS,
        ]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        for name in RESULT_FILES:
            (out_dir / name).unlink(missing_ok=True)
        return path

    s, s4 = stats(bets), stats(bets_4c)
    lo, hi = bootstrap_range(bets)
    wlo, whi = block_bootstrap_range(bets)
    ours, market = brier(rows)
    better = "ours" if ours < market else "the market's"
    if is_incomplete(missing):
        counts = ", ".join(f"{k} {n:,}" for k, n in missing.items() if n)
        lines += [
            f"> **Warning: incomplete data ({counts}).** Shown because of `--allow-incomplete`. This is not the "
            "sample the rule was fixed for; the latest months are the most likely to be missing.",
            "",
        ]
    lines += [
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
        f"| 95% range resampling whole weeks (more conservative, not used for the verdict) | {_usd(wlo)} to {_usd(whi)} |",
        f"| profit at {ADDED_COST_ALT * 100:.0f}c added cost (picks redone) | {_usd(s4['profit'])} on {s4['bets']} bets |",
        f"| accuracy (Brier, lower is better): ours / market | {_num(ours)} / {_num(market)} |",
        "",
        "Plain words:",
        f"- Profit per bet is the average gain or loss on one ${STAKE:.0f} bet, after the assumed costs.",
        "- The 95% range is how far that average could move by luck. If it includes zero, the result could be noise.",
        f"- Brier measures how close the probabilities were to what happened (0 is perfect). Here {better} were closer.",
        "",
        *_data_lines(funnel, coverage, missing, holes),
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
        "Descriptive only: with about 50 cities, a few will look good or bad by chance.",
        "",
        "| series | bets | win rate | profit | profit/bet | Brier ours | Brier market |",
        "|---|---|---|---|---|---|---|",
        *_grouped(bets, rows, lambda r: r["series"]),
        "",
        *RULE_AND_LIMITS,
    ]
    if diagnostics:
        lines += ["## Diagnostics (not part of the verdict)", "", *diagnostics, ""]
    lines += ["Files: `bets.csv`, `bets_4c.csv`, `buckets.csv` in this folder."]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    pd.DataFrame(bets).to_csv(out_dir / "bets.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(bets_4c).to_csv(out_dir / "bets_4c.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(rows).to_csv(out_dir / "buckets.csv", index=False, encoding="utf-8-sig")
    return path

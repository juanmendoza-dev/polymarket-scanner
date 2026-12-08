"""Per-category / per-series rollups, the shortlist score, and summary.md."""

from decimal import Decimal
from pathlib import Path

import pandas as pd

EVENTS_PER_WEEK = {
    "5m": 2016, "15m": 672, "hourly": 168, "4h": 42, "daily": 7, "weekly": 1, "monthly": 0.25, "annual": 1 / 52,
}

SCORE_FORMULA = (
    "score = n_fits_bankroll_per_week × (1 if reference_source != \"none\" else 0) "
    "× min(1, median_fillable_usd / 100) / max(1, median_spread_cents)\n"
    "n_fits_bankroll_per_week = (n_fits_bankroll / n_open_events) × events_per_week "
    "{5m: 2016, 15m: 672, hourly: 168, 4h: 42, daily: 7, weekly: 1, monthly: 0.25, annual: 1/52}; "
    "other recurrence → n_fits_bankroll"
)

CAVEATS = (
    "- This measures **tradeability and checkability only**, not edge. Nothing here says a market is profitable.\n"
    "- It is a single snapshot. Books are thinner at some hours; compare at least two runs before trusting it.\n"
    "- Categories come from Gamma tags, which are imperfect. Check the category rules against the top tags."
)


def _missing(x) -> bool:
    return x is None or (isinstance(x, float) and pd.isna(x))


def series_score(
    n_fits: int,
    n_open_events: int,
    recurrence: str | None,
    ref_source: str,
    median_fillable: float | None,
    median_spread: float | None,
) -> float:
    if ref_source == "none" or _missing(median_fillable) or _missing(median_spread):
        return 0.0
    per_week = EVENTS_PER_WEEK.get(recurrence)
    if per_week is None or not n_open_events:
        fits_per_week = n_fits
    else:
        fits_per_week = n_fits / n_open_events * per_week
    return fits_per_week * min(1.0, median_fillable / 100) / max(1.0, median_spread)


def _mode(s: pd.Series):
    s = s.dropna()
    return s.mode().iloc[0] if len(s) else None


def category_table(df: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for cat, g in df.groupby("category"):
        pf = g[g["passed_prefilter"]]
        n_pf = len(pf)
        n_fits = int(g["fits_bankroll"].sum())
        recur = g.dropna(subset=["series_slug"]).drop_duplicates("series_slug")["series_recurrence"]
        rows.append(
            {
                "category": cat,
                "n_markets_open": len(g),
                "n_prefiltered": n_pf,
                "n_fits_bankroll": n_fits,
                "pct_fits": n_fits / n_pf if n_pf else None,
                "median_spread_cents": pf["spread_cents"].median(),
                "p25_spread_cents": pf["spread_cents"].quantile(0.25),
                "median_fillable_usd": pf["fillable_usd_at_max_slippage"].median(),
                "median_volume_24h": pf["volume_24h"].median(),
                "sum_volume_24h": g["volume_24h"].sum(),
                "median_hours_to_end": pf["hours_to_end"].median(),
                "fee_rate_mode": _mode(g["fee_rate"]),
                "reference_source": _mode(g["reference_source"]),
                "n_series_daily": int((recur == "daily").sum()),
                "n_series_weekly": int((recur == "weekly").sum()),
            }
        )
    out = pd.DataFrame(rows)
    return out.sort_values(["n_fits_bankroll", "n_prefiltered"], ascending=False, kind="stable").reset_index(drop=True)


def series_table(df: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for slug, g in df.dropna(subset=["series_slug"]).groupby("series_slug"):
        pf = g[g["passed_prefilter"]]
        if pf.empty:
            continue
        row = {
            "series_slug": slug,
            "recurrence": _mode(g["series_recurrence"]),
            "category": _mode(g["category"]),
            "n_open_markets": len(g),
            "n_open_events": g["event_id"].nunique(),
            "n_fits_bankroll": int(g["fits_bankroll"].sum()),
            "median_spread_cents": pf["spread_cents"].median(),
            "median_fillable_usd": pf["fillable_usd_at_max_slippage"].median(),
            "median_volume_24h": pf["volume_24h"].median(),
            "fee_rate": _mode(g["fee_rate"]),
            "resolution_source_example": next((s for s in g["resolution_source"] if s), ""),
            "reference_source": _mode(g["reference_source"]),
        }
        row["score"] = series_score(
            row["n_fits_bankroll"], row["n_open_events"], row["recurrence"], row["reference_source"],
            row["median_fillable_usd"], row["median_spread_cents"],
        )
        rows.append(row)
    out = pd.DataFrame(rows, columns=None if rows else ["series_slug", "score"])
    return out.sort_values("score", ascending=False, kind="stable").reset_index(drop=True)


def _fmt(x, spec: str = "", suffix: str = "") -> str:
    if _missing(x):
        return "-"
    return f"{x:{spec}}{suffix}"


def _md_table(headers: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    lines += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(lines)


def _top_levels(book: dict | None, n: int = 3) -> str:
    if not book:
        return "_no book_"
    bids = sorted(book.get("bids") or [], key=lambda lv: Decimal(lv["price"]), reverse=True)[:n]
    asks = sorted(book.get("asks") or [], key=lambda lv: Decimal(lv["price"]))[:n]
    rows = []
    for i in range(max(len(bids), len(asks))):
        b = bids[i] if i < len(bids) else None
        a = asks[i] if i < len(asks) else None
        rows.append([
            b["price"] if b else "", b["size"] if b else "", a["price"] if a else "", a["size"] if a else "",
        ])
    return _md_table(["bid", "bid size", "ask", "ask size"], rows) if rows else "_empty book_"


def _example(g: pd.DataFrame) -> pd.Series:
    fits = g[g["fits_bankroll"]]
    pool = fits if not fits.empty else g[g["passed_prefilter"]]
    return pool.sort_values("spread_cents", na_position="last").iloc[0]


def write_report(
    run_dir: Path, df: pd.DataFrame, meta: dict, books: dict[str, dict], exclude: list[str] = ()
) -> Path:
    run_dir = Path(run_dir)
    cats = category_table(df)
    series = series_table(df)
    cats.to_csv(run_dir / "categories.csv", index=False, encoding="utf-8-sig")
    series.to_csv(run_dir / "series.csv", index=False, encoding="utf-8-sig")

    duration = meta.get("duration_s")
    dur = f"{int(duration) // 60}m {int(duration) % 60:02d}s" if duration is not None else "?"
    out = [
        f"# Scan {meta.get('run_id', '?')}  ({dur})",
        "",
        f"listed {meta.get('n_listed', 0):,} → orderbook {meta.get('n_orderbook', 0):,} → "
        f"prefiltered {meta.get('n_prefiltered', 0):,} → books {meta.get('n_books', 0):,} → "
        f"fits bankroll {meta.get('n_fits', 0):,}",
        "",
        f"skipped book tokens: {meta.get('n_skipped_book_tokens', 0)} · failed series lookups: "
        f"{meta.get('n_failed_series', 0)}",
        "",
    ]
    if "finished_at" not in meta:
        out += ["**INCOMPLETE SCAN: the scan never finished, so this is built from partial raw data.**", ""]
    out += [
        "## Categories",
        "",
        _md_table(
            ["category", "open", "prefiltered", "fits", "median spread", "median fillable $", "vol24h med", "fee", "reference"],
            [
                [
                    r.category, f"{r.n_markets_open:,}", f"{r.n_prefiltered:,}", f"{r.n_fits_bankroll:,}",
                    _fmt(r.median_spread_cents, ".1f", "c"), _fmt(r.median_fillable_usd, ",.0f"),
                    _fmt(r.median_volume_24h, ",.0f"), _fmt(r.fee_rate_mode, "g"), r.reference_source or "none",
                ]
                for r in cats.itertuples()
            ],
        ),
        "",
        "## Shortlist",
        "",
        "```",
        SCORE_FORMULA,
        "```",
        "",
    ]
    if exclude:
        out += [f"_excluded from shortlist: {', '.join(exclude)} (still in the category table and series.csv)_", ""]
    top = series[~series["category"].isin(exclude)].head(10) if len(series) else series
    if top.empty:
        out.append("_No series had a prefiltered market._")
    for i, r in enumerate(top.itertuples(), 1):
        out.append(
            f"{i}. **{r.series_slug}** — score {r.score:.2f} — "
            f"{'no recurrence' if _missing(r.recurrence) else r.recurrence}, "
            f"{r.category}, {r.n_fits_bankroll}/{r.n_open_markets} fit across {r.n_open_events} open events, "
            f"median spread {_fmt(r.median_spread_cents, '.1f', 'c')}, "
            f"median fillable ${_fmt(r.median_fillable_usd, ',.0f')}, reference: {r.reference_source}"
        )
    for r in top.itertuples():
        ex = _example(df[df["series_slug"] == r.series_slug])
        label = ex["question"] + (f" — {ex['group_item_title']}" if ex.get("group_item_title") else "")
        token = ex["token_ids"][0] if len(ex["token_ids"]) else None
        out += [
            "",
            f"### {r.series_slug}",
            "",
            f"Example: {label} (spread {_fmt(ex['spread_cents'], '.1f', 'c')})",
            "",
            _top_levels(books.get(token)),
            "",
            "> " + (ex.get("description") or "")[:300].replace("\n", " "),
        ]
    out += ["", "## Caveats", "", CAVEATS, ""]

    path = run_dir / "summary.md"
    path.write_text("\n".join(out), encoding="utf-8")
    return path

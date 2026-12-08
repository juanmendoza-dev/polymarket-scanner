"""scan = fetch raw files, then build. report = build on an existing run dir (no network)."""

import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pandas as pd

from pmscan import classify
from pmscan.clob import books_from_raw, fetch_books
from pmscan.filters import fits_bankroll, hours_to_end, passes_prefilter
from pmscan.gamma import fetch_series, list_markets, markets_from_raw
from pmscan.http import Http
from pmscan.metrics import book_metrics
from pmscan.parse import orderbook_ok, parse_market
from pmscan.rawio import read_json, read_jsonl, write_json
from pmscan.report import write_report

PREFILTER_WARN = 20_000


def build(run_dir: Path, cfg: dict) -> tuple[pd.DataFrame, dict, dict]:
    """Turn raw/ into one row per market. Uses meta.json's scan_time, never the current time."""
    run_dir = Path(run_dir)
    raw = run_dir / "raw"
    meta = read_json(raw / "meta.json")
    scan_time = datetime.fromisoformat(meta["scan_time"])
    series = {s["slug"]: s for s in read_jsonl(raw / "series.jsonl")}
    books = books_from_raw(read_jsonl(raw / "books.jsonl"))
    bank = cfg["bankroll"]
    # books were only fetched for markets passing the scan-time prefilter; a looser one now can't add any
    scan_cfg = {"prefilter": meta["prefilter"]} if "prefilter" in meta else cfg

    records = []
    for market in markets_from_raw(read_jsonl(raw / "markets.jsonl")):
        row = parse_market(market)
        category = classify.categorize(row)
        rec = asdict(row)
        rec.update(
            run_id=meta["run_id"],
            category=category,
            reference_source=classify.reference_source(category),
            kalshi_hint=classify.kalshi_hint(category),
            station=classify.station(row) if category.startswith("weather") else None,
            series_recurrence=(series.get(row.series_slug) or {}).get("recurrence"),
            orderbook_ok=orderbook_ok(row),
            passed_prefilter=passes_prefilter(row, scan_time, cfg) and passes_prefilter(row, scan_time, scan_cfg),
            hours_to_end=hours_to_end(row.end_date, scan_time),
        )
        tokens = row.token_ids
        if rec["passed_prefilter"]:
            m = book_metrics(
                books.get(tokens[0]) if tokens else None,
                books.get(tokens[1]) if len(tokens) > 1 else None,
                row.fee_rate, row.fee_exponent, bank["bet_sizes_usd"], bank["max_slippage_cents"],
            )
        else:
            m = book_metrics(None, None, row.fee_rate, row.fee_exponent, bank["bet_sizes_usd"], bank["max_slippage_cents"])
            m["notes"] = []
        notes = row.notes + m.pop("notes")
        if rec["station"]:
            notes.append(f"station={rec['station']}")
        rec.update(m)
        rec["has_book"] = bool(tokens) and tokens[0] in books
        rec["fits_bankroll"] = fits_bankroll(rec, cfg)
        rec["notes"] = "; ".join(notes)
        records.append(rec)

    df = pd.DataFrame(records)
    meta.update(
        n_listed=len(df),
        n_orderbook=int(df["orderbook_ok"].sum()) if len(df) else 0,
        n_prefiltered=int(df["passed_prefilter"].sum()) if len(df) else 0,
        n_books=int((df["passed_prefilter"] & df["has_book"]).sum()) if len(df) else 0,
        n_fits=int(df["fits_bankroll"].sum()) if len(df) else 0,
    )
    write_json(raw / "meta.json", meta)
    df.to_parquet(run_dir / "markets.parquet", index=False)
    df.to_csv(run_dir / "markets.csv", index=False, encoding="utf-8-sig")  # BOM so Excel reads °F right
    return df, meta, books


async def scan(
    cfg: dict,
    out_dir: Path,
    limit_pages: int | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    now: datetime | None = None,
) -> Path:
    started = time.monotonic()
    scan_time = now or datetime.now(timezone.utc)
    run_id = scan_time.strftime("%Y-%m-%dT%H%MZ")
    run_dir = Path(out_dir) / run_id
    raw = run_dir / "raw"
    raw.mkdir(parents=True, exist_ok=False)
    meta = {"run_id": run_id, "scan_time": scan_time.isoformat(), "prefilter": cfg["prefilter"]}
    write_json(raw / "meta.json", meta)

    async with Http(cfg["http"], transport=transport) as http:
        print("listing markets...", flush=True)
        markets = await list_markets(http, raw / "markets.jsonl", limit_pages)
        rows = [parse_market(m) for m in markets]
        print(f"  {len(rows):,} markets", flush=True)

        slugs = {r.series_slug for r in rows if r.series_slug}
        print(f"fetching {len(slugs):,} series...", flush=True)
        _, n_failed_series = await fetch_series(http, slugs, raw / "series.jsonl")

        prefiltered = [r for r in rows if passes_prefilter(r, scan_time, cfg)]
        if len(prefiltered) > PREFILTER_WARN:
            print(f"  warning: {len(prefiltered):,} markets passed the prefilter; raise [prefilter] thresholds")
        tokens = list(dict.fromkeys(t for r in prefiltered for t in r.token_ids))
        print(f"fetching books for {len(prefiltered):,} markets ({len(tokens):,} tokens)...", flush=True)
        _, n_skipped = await fetch_books(http, tokens, cfg["http"]["books_batch_size"], raw / "books.jsonl")

    meta.update(
        finished_at=datetime.now(timezone.utc).isoformat(),
        duration_s=round(time.monotonic() - started),
        n_skipped_book_tokens=n_skipped,
        n_failed_series=n_failed_series,
    )
    write_json(raw / "meta.json", meta)

    df, meta, books = build(run_dir, cfg)
    write_report(run_dir, df, meta, books, cfg["report"]["shortlist_exclude_categories"])
    print(
        f"listed {meta['n_listed']:,} → orderbook {meta['n_orderbook']:,} → prefiltered {meta['n_prefiltered']:,}"
        f" → books {meta['n_books']:,} → fits bankroll {meta['n_fits']:,}"
    )
    print("top tags:", ", ".join(f"{t} ({n})" for t, n in classify.top_tags(rows, 50)))
    return run_dir

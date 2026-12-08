import argparse
import asyncio
import sys
from pathlib import Path

from pmscan import pipeline
from pmscan.config import load_config
from pmscan.http import ClobForbidden
from pmscan.report import write_report


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles default to cp1252; °F would crash

    parser = argparse.ArgumentParser(prog="pmscan", description="Read-only Polymarket tradeability scanner")
    sub = parser.add_subparsers(dest="command", required=True)

    scan = sub.add_parser("scan", help="snapshot all open markets + books, then write the report")
    scan.add_argument("--config", default="config.toml")
    scan.add_argument("--out", default="data")
    scan.add_argument("--limit-pages", type=int, default=None, help="dev run: only list N pages of 100 markets")

    report = sub.add_parser("report", help="rebuild the report from a saved run dir (no network)")
    report.add_argument("run_dir")
    report.add_argument("--config", default="config.toml")

    args = parser.parse_args(argv)
    cfg = load_config(args.config)

    if args.command == "scan":
        try:
            run_dir = asyncio.run(pipeline.scan(cfg, Path(args.out), args.limit_pages))
        except ClobForbidden as e:
            print(f"error: {e}")
            return 2
        except FileExistsError as e:
            print(f"error: run dir {e.filename or e} already exists (run ids are per minute); wait a minute and rerun")
            return 1
        print(f"summary: {run_dir / 'summary.md'}")
        return 0

    run_dir = Path(args.run_dir)
    if not (run_dir / "raw" / "meta.json").exists():
        print(f"error: {run_dir} has no raw/meta.json, not a scan run dir")
        return 1
    df, meta, books = pipeline.build(run_dir, cfg)
    print(f"summary: {write_report(run_dir, df, meta, books, cfg['report']['shortlist_exclude_categories'])}")
    return 0

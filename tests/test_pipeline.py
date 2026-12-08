import json
from datetime import datetime

import pandas as pd
import pytest

from conftest import SCAN_NOW, load_fixture, mock_api
from pmscan import pipeline
from pmscan.config import load_config
from pmscan.rawio import read_json

CFG = load_config("config.toml")


def bucket_tokens(title):
    m = next(m for m in load_fixture("weather_markets.json") if m["groupItemTitle"] == title)
    return json.loads(m["clobTokenIds"])


async def run_scan(tmp_path, **kw):
    return await pipeline.scan(CFG, tmp_path, transport=mock_api(**kw), now=SCAN_NOW)


@pytest.mark.anyio
async def test_scan_end_to_end_offline(tmp_path):
    run_dir = await run_scan(tmp_path)
    assert run_dir.name == "2026-12-07T1800Z"
    for f in ["raw/markets.jsonl", "raw/series.jsonl", "raw/books.jsonl", "raw/meta.json",
              "markets.parquet", "markets.csv", "summary.md", "categories.csv", "series.csv"]:
        assert (run_dir / f).exists(), f
    df = pd.read_parquet(run_dir / "markets.parquet")
    weather = df[df["series_slug"] == "chicago-daily-weather"]
    assert len(weather) == 11
    assert (weather["category"] == "weather-daily-temp").all()
    assert (weather["series_recurrence"] == "daily").all()
    bucket = weather[weather["group_item_title"] == "46-47°F"].iloc[0]
    assert bucket["best_ask"] == pytest.approx(0.54)
    assert bucket["station"] == "KORD"
    meta = read_json(run_dir / "raw" / "meta.json")
    assert meta["n_listed"] == len(df)
    assert meta["n_books"] >= 3
    assert "chicago-daily-weather" in (run_dir / "summary.md").read_text(encoding="utf-8")


@pytest.mark.anyio
async def test_build_uses_meta_scan_time(tmp_path):
    run_dir = await run_scan(tmp_path)
    df1, meta, _ = pipeline.build(run_dir, CFG)
    df2, _, _ = pipeline.build(run_dir, CFG)  # "report run days later": same raw, same meta
    pd.testing.assert_series_equal(df1["hours_to_end"], df2["hours_to_end"])
    pd.testing.assert_series_equal(df1["fits_bankroll"], df2["fits_bankroll"])
    row = df1[df1["group_item_title"] == "46-47°F"].iloc[0]
    end = pd.Timestamp(row["end_date"]).to_pydatetime()
    scan_time = datetime.fromisoformat(meta["scan_time"])
    assert row["hours_to_end"] == pytest.approx((end - scan_time).total_seconds() / 3600)
    assert row["hours_to_end"] == pytest.approx(18.0)


@pytest.mark.anyio
async def test_build_missing_book_doesnt_crash(tmp_path):
    yes_token = bucket_tokens("46-47°F")[0]
    run_dir = await run_scan(tmp_path, drop_books={yes_token})
    df = pd.read_parquet(run_dir / "markets.parquet")
    row = df[df["group_item_title"] == "46-47°F"].iloc[0]
    assert pd.isna(row["best_ask"])
    assert "no book" in row["notes"]
    assert not row["fits_bankroll"]


@pytest.mark.anyio
async def test_scan_refuses_to_reuse_run_dir(tmp_path):
    await run_scan(tmp_path)
    with pytest.raises(FileExistsError):
        await run_scan(tmp_path)


def test_looser_prefilter_at_report_time_cant_exceed_scan(tmp_path):
    import asyncio

    strict = json.loads(json.dumps(CFG))
    strict["prefilter"] = {"min_volume_24h": 3000, "min_liquidity": 1e12}
    run_dir = asyncio.run(pipeline.scan(strict, tmp_path, transport=mock_api(), now=SCAN_NOW))
    scanned = read_json(run_dir / "raw" / "meta.json")["n_prefiltered"]
    df, meta, _ = pipeline.build(run_dir, CFG)  # looser than the scan
    assert 0 < scanned < len(df)
    assert meta["n_prefiltered"] == scanned


def test_csv_has_bom_for_excel(tmp_path):
    import asyncio

    run_dir = asyncio.run(run_scan(tmp_path))
    for name in ["markets.csv", "categories.csv", "series.csv"]:
        assert (run_dir / name).read_bytes().startswith(b"\xef\xbb\xbf"), name


def test_build_rebuilds_with_new_config(tmp_path):
    import asyncio

    run_dir = asyncio.run(run_scan(tmp_path))
    strict = json.loads(json.dumps(CFG))
    strict["fit"]["max_spread_cents"] = 0.0
    df, _, _ = pipeline.build(run_dir, strict)
    assert not df["fits_bankroll"].any()

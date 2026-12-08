import pandas as pd
import pytest

from pmscan.report import category_table, series_score, series_table, write_report


def mk(**kw):
    base = dict(
        market_id="m",
        question="q",
        group_item_title=None,
        event_id="e1",
        series_slug=None,
        series_recurrence=None,
        category="other",
        reference_source="none",
        orderbook_ok=True,
        passed_prefilter=True,
        fits_bankroll=False,
        spread_cents=2.0,
        fillable_usd_at_max_slippage=80.0,
        volume_24h=100.0,
        hours_to_end=20.0,
        fee_rate=0.01,
        token_ids=["y", "n"],
        resolution_source="",
        description="rules",
    )
    base.update(kw)
    return base


WEATHER = dict(
    series_slug="chicago-daily-weather",
    series_recurrence="daily",
    category="weather-daily-temp",
    reference_source="nws/ecmwf forecasts + METAR station",
)


def sample_df():
    return pd.DataFrame(
        [
            mk(market_id="1", event_id="e1", fits_bankroll=True, group_item_title="46-47°F", **WEATHER),
            mk(market_id="2", event_id="e1", fits_bankroll=True, spread_cents=4.0, **WEATHER),
            mk(market_id="3", event_id="e2", fits_bankroll=False, spread_cents=9.0, **WEATHER),
            mk(market_id="4", series_slug="dead-series", series_recurrence="weekly", passed_prefilter=False,
               spread_cents=None, fillable_usd_at_max_slippage=None),
            mk(market_id="5", series_slug=None, category="politics", fits_bankroll=True),
            mk(market_id="6", series_slug=None, category="politics", orderbook_ok=False, passed_prefilter=False),
        ]
    )


def test_score_daily():
    s = series_score(22, 2, "daily", "nws", 85, 2.9)
    assert s == pytest.approx(77 * 0.85 / 2.9)


def test_score_no_reference_is_zero():
    assert series_score(22, 2, "daily", "none", 85, 2.9) == 0


def test_score_spread_floor():
    assert series_score(7, 1, "weekly", "x", 100, 0.5) == pytest.approx(7.0)


def test_score_unknown_recurrence():
    assert series_score(3, 3, None, "x", 200, 1.0) == pytest.approx(3.0)


@pytest.mark.parametrize("recurrence, per_week", [("5m", 2016), ("15m", 672), ("4h", 42), ("annual", 1 / 52)])
def test_score_short_and_long_recurrences(recurrence, per_week):
    assert series_score(1, 1, recurrence, "x", 100, 1.0) == pytest.approx(per_week)


def test_shortlist_excludes_configured_categories(tmp_path):
    meta = {"run_id": "r", "duration_s": 1}
    crypto = mk(market_id="9", series_slug="btc-5m", series_recurrence="5m", category="crypto-shortterm",
                reference_source="exchange spot/options prices", fits_bankroll=True)
    df = pd.concat([sample_df(), pd.DataFrame([crypto])], ignore_index=True)
    text = write_report(tmp_path, df, meta, {}, exclude=["crypto-shortterm"]).read_text(encoding="utf-8")
    shortlist = text.split("## Shortlist")[1].split("## Caveats")[0]
    assert "btc-5m" not in shortlist
    assert "chicago-daily-weather" in shortlist
    assert "excluded from shortlist: crypto-shortterm" in shortlist
    assert "btc-5m" in (tmp_path / "series.csv").read_text(encoding="utf-8")


def test_incomplete_scan_is_flagged(tmp_path):
    text = write_report(tmp_path, sample_df(), {"run_id": "r"}, {}).read_text(encoding="utf-8")
    assert "INCOMPLETE SCAN" in text
    done = write_report(tmp_path, sample_df(), {"run_id": "r", "finished_at": "x"}, {}).read_text(encoding="utf-8")
    assert "INCOMPLETE" not in done


def test_score_missing_medians():
    assert series_score(3, 1, "daily", "x", None, 2.0) == 0


def test_series_table_excludes_unprefiltered_and_none_slug():
    st = series_table(sample_df())
    assert list(st["series_slug"]) == ["chicago-daily-weather"]
    r = st.iloc[0]
    assert r["n_open_markets"] == 3
    assert r["n_open_events"] == 2
    assert r["n_fits_bankroll"] == 2
    assert r["recurrence"] == "daily"
    assert r["median_spread_cents"] == pytest.approx(4.0)
    # (2 fits / 2 events) * 7 per week * min(1, 80/100) / max(1, 4)
    assert r["score"] == pytest.approx(1 * 7 * 0.8 / 4)


def test_category_table_columns_and_sort():
    ct = category_table(sample_df())
    assert list(ct.columns) == [
        "category", "n_markets_open", "n_prefiltered", "n_fits_bankroll", "pct_fits",
        "median_spread_cents", "p25_spread_cents", "median_fillable_usd", "median_volume_24h",
        "sum_volume_24h", "median_hours_to_end", "fee_rate_mode", "reference_source",
        "n_series_daily", "n_series_weekly",
    ]
    assert list(ct["category"]) == ["weather-daily-temp", "politics", "other"]
    w = ct.iloc[0]
    assert (w["n_markets_open"], w["n_prefiltered"], w["n_fits_bankroll"]) == (3, 3, 2)
    assert w["n_series_daily"] == 1
    p = ct.iloc[1]
    assert (p["n_markets_open"], p["n_prefiltered"]) == (2, 1)


def test_write_report_utf8(tmp_path):
    meta = {"run_id": "2026-12-08T1430Z", "duration_s": 462, "n_listed": 6, "n_orderbook": 5,
            "n_prefiltered": 4, "n_books": 4, "n_fits": 3, "n_skipped_book_tokens": 0, "n_failed_series": 0}
    books = {"y": {"bids": [{"price": "0.50", "size": "146"}, {"price": "0.51", "size": "6"}],
                   "asks": [{"price": "0.57", "size": "32"}, {"price": "0.55", "size": "142"}]}}
    no_recurrence = mk(market_id="7", series_slug="one-off", series_recurrence=None, category="politics")
    df = pd.concat([sample_df(), pd.DataFrame([no_recurrence])], ignore_index=True)
    path = write_report(tmp_path, df, meta, books)
    text = path.read_text(encoding="utf-8")
    assert "°F" in text
    assert "Shortlist" in text and "Caveats" in text
    assert "listed 6" in text and "fits bankroll 3" in text
    assert "score =" in text
    assert "0.55" in text  # best ask level shown in the example book
    assert "nan" not in text
    assert (tmp_path / "categories.csv").read_text(encoding="utf-8-sig").startswith("category,")
    assert "chicago-daily-weather" in (tmp_path / "series.csv").read_text(encoding="utf-8")

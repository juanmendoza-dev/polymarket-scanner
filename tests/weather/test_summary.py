import math
from datetime import date, timedelta

import pytest

from pmscan.weather.summary import block_bootstrap_range, bootstrap_range, brier, stats, verdict, write_summary


def bet(target, profit, won=None, series="a"):
    return {"target": target, "profit": profit, "won": profit > 0 if won is None else won, "series": series,
            "bucket": "13°C", "prob": 0.4, "mid": 0.3, "cost": 0.32, "edge": 0.08}


@pytest.mark.parametrize(
    "profit, lo, profit_4c, expected",
    [
        (-1.0, -0.5, -2.0, "Dead"),
        (0.0, math.nan, 0.0, "Dead"),  # zero bets
        (5.0, 0.01, 1.0, "Promising"),
        (5.0, 0.01, -1.0, "Unclear"),
        (5.0, -0.10, 3.0, "Unclear"),
    ],
)
def test_verdict(profit, lo, profit_4c, expected):
    assert verdict(profit, lo, profit_4c) == expected


def test_stats():
    s = stats([bet(date(2026, 6, 1), 3.0), bet(date(2026, 6, 1), -2.0), bet(date(2026, 6, 2), -2.0)])
    assert s == {"bets": 3, "wins": 1, "win_rate": pytest.approx(1 / 3), "profit": pytest.approx(-1.0),
                 "profit_per_bet": pytest.approx(-1 / 3)}
    assert stats([])["bets"] == 0 and stats([])["profit"] == 0.0


def test_bootstrap_resamples_whole_dates():
    one_date = [bet(date(2026, 6, 1), p) for p in (5.0, -2.0, -2.0, 4.0)]
    lo, hi = bootstrap_range(one_date)
    assert lo == pytest.approx(1.25) and hi == pytest.approx(1.25)  # one cluster: every resample is the same


def test_bootstrap_is_deterministic_and_brackets_the_mean():
    bets = [bet(date(2026, 6, d), p) for d in range(1, 29) for p in ((3.0,) if d % 3 else (-2.0, -2.0))]
    a, b = bootstrap_range(bets), bootstrap_range(bets)
    assert a == b
    ppb = stats(bets)["profit_per_bet"]
    assert a[0] < ppb < a[1]


def test_bootstrap_no_bets():
    lo, hi = bootstrap_range([])
    assert math.isnan(lo) and math.isnan(hi)


def test_brier():
    rows = [{"prob": 0.8, "market": 0.5, "won": True}, {"prob": 0.2, "market": 0.5, "won": False}]
    ours, market = brier(rows)
    assert ours == pytest.approx(0.04)
    assert market == pytest.approx(0.25)


def test_write_summary(tmp_path):
    bets = [bet(date(2026, 6, d), 3.0 if d % 2 else -2.0) for d in range(1, 21)]
    bets += [bet(date(2026, 7, d), -2.0, series="b") for d in range(1, 5)]
    rows = [{"slug": "x", "target": date(2026, 6, 1), "series": "a", "bucket": "13°C", "prob": 0.6, "market": 0.5,
             "won": True}]
    funnel = [("city-days since 2026-04-03", 100), ("no station", 3), ("warm-up", 40), ("bets", 24)]
    path = write_summary(tmp_path, bets, bets[:5], rows, funnel, {"generated": "2026-12-08 03:00 UTC"})
    text = path.read_text(encoding="utf-8")
    assert path == tmp_path / "summary.md"
    assert "## Verdict" in text
    assert "no station | 3" in text
    assert "2026-06" in text and "2026-07" in text
    assert "°C" in text or "13°C" in (tmp_path / "bets.csv").read_text(encoding="utf-8-sig")
    assert (tmp_path / "bets.csv").read_bytes().startswith(b"\xef\xbb\xbf")
    assert (tmp_path / "bets_4c.csv").exists() and (tmp_path / "buckets.csv").exists()


def test_ranges_dont_depend_on_bet_order():
    """Continuous profits, 1-4 bets on each of 60 dates (9 weeks), so every date and week total is different and
    resampling clusters in another order would give another range. Equal up to the last bits only: a date's total
    is summed in the order its bets come in."""
    import random

    rng = random.Random(7)
    bets = [bet(date(2026, 6, 1) + timedelta(days=d), rng.gauss(0.0, 2.0))
            for d in range(60) for _ in range(rng.randint(1, 4))]
    shuffled = bets[:]
    random.Random(1).shuffle(shuffled)
    assert bootstrap_range(shuffled) == pytest.approx(bootstrap_range(bets), rel=1e-12, abs=0)
    assert block_bootstrap_range(shuffled) == pytest.approx(block_bootstrap_range(bets), rel=1e-12, abs=0)


def test_week_blocks_are_wider_when_profits_run_in_streaks():
    """Good and bad weeks: dates within a week move together, so resampling dates understates the spread."""
    import random

    rng = random.Random(0)
    bets = []
    for week in range(20):
        shock = rng.choice((1.5, -1.5))
        for d in range(7):
            day = date(2026, 6, 1) + timedelta(days=7 * week + d)
            bets += [bet(day, shock + rng.gauss(0, 0.5)) for _ in range(5)]
    lo_d, hi_d = bootstrap_range(bets)
    lo_w, hi_w = block_bootstrap_range(bets)
    assert hi_w - lo_w > 1.5 * (hi_d - lo_d)


def test_summary_shows_the_week_range_next_to_the_spec_range(tmp_path):
    bets = [bet(date(2026, 6, d), 3.0 if d % 2 else -2.0) for d in range(1, 21)]
    text = write_summary(tmp_path, bets, bets, [], [], {}).read_text(encoding="utf-8")
    lines = text.splitlines()
    i = next(i for i, l in enumerate(lines) if "whole dates resampled" in l)
    assert "resampling whole weeks (more conservative, not used for the verdict)" in lines[i + 1]

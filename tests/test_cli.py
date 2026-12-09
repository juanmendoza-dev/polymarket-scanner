import asyncio

import pytest

from conftest import SCAN_NOW, mock_api
from pmscan import cli, pipeline
from pmscan.config import load_config


def test_report_command_offline(tmp_path, capsys):
    run_dir = asyncio.run(pipeline.scan(load_config(), tmp_path, transport=mock_api(), now=SCAN_NOW))
    (run_dir / "summary.md").unlink()
    assert cli.main(["report", str(run_dir)]) == 0
    assert (run_dir / "summary.md").exists()
    assert "summary.md" in capsys.readouterr().out


def test_report_missing_run_dir(tmp_path, capsys):
    assert cli.main(["report", str(tmp_path / "nope")]) == 1
    assert "no raw/meta.json" in capsys.readouterr().out


def test_scan_existing_run_dir_is_a_clean_error(tmp_path, capsys, monkeypatch):
    async def exists(*args, **kwargs):
        raise FileExistsError("data/2026-12-07T2359Z/raw")

    monkeypatch.setattr(pipeline, "scan", exists)
    assert cli.main(["scan", "--out", str(tmp_path)]) == 1
    assert "already exists" in capsys.readouterr().out


def test_help_exits_zero():
    with pytest.raises(SystemExit) as exc:
        cli.main(["--help"])
    assert exc.value.code == 0


def test_backtest_download_only_passes_flags(monkeypatch, capsys):
    from pmscan.weather import commands

    seen = {}

    async def fake_download(cfg, http, now, refresh_events, max_forecast_calls):
        seen.update(refresh=refresh_events, max_calls=max_forecast_calls, series=len(cfg["weather"]["series"]))
        return {"city_days": 1, "forecast_jobs": 1, "prices": {}, "forecasts": {"fetched": 1, "stopped_at_budget": False}}

    monkeypatch.setattr(commands, "download", fake_download)
    assert cli.main(["backtest", "--download-only", "--max-forecast-calls", "50", "--refresh-events"]) == 0
    assert seen == {"refresh": True, "max_calls": 50, "series": 49}


def test_backtest_quota_is_a_clean_stop(monkeypatch, capsys):
    from pmscan.weather import commands
    from pmscan.weather.forecasts import QuotaExhausted

    async def quota(*args, **kwargs):
        raise QuotaExhausted("Daily API request limit exceeded")

    monkeypatch.setattr(commands, "download", quota)
    assert cli.main(["backtest", "--download-only"]) == 3
    assert "rerun" in capsys.readouterr().out


def test_backtest_prints_verdict(monkeypatch, capsys, tmp_path):
    from pmscan.weather import commands

    seen = {}

    async def fake_backtest(cfg, http, now, refresh_events, max_forecast_calls, allow_incomplete):
        seen["allow_incomplete"] = allow_incomplete
        return tmp_path / "summary.md", "Unclear"

    monkeypatch.setattr(commands, "backtest", fake_backtest)
    assert cli.main(["backtest"]) == 0
    out = capsys.readouterr().out
    assert "verdict: Unclear" in out and "summary.md" in out
    assert seen["allow_incomplete"] is False
    assert cli.main(["backtest", "--allow-incomplete"]) == 0
    assert seen["allow_incomplete"] is True


def test_check_logs_picks(monkeypatch, capsys):
    from collections import Counter

    from pmscan.weather import live

    pick = {"slug": "highest-temperature-in-chicago-on-december-8-2026", "bucket": "46-47°F", "prob": 0.61,
            "ask": 0.4, "cost": 0.4024, "edge": 0.2076, "fillable_usd": 75.0, "comparable": True,
            "minutes_from_entry": -12, "run": "2026-12-07T12"}
    logged = {}

    async def fake_check(cfg, http, now):
        return [pick], Counter({"warm-up": 2})

    def fake_append(path, picks):
        logged.update(path=path, picks=picks)
        return 1

    monkeypatch.setattr(live, "check", fake_check)
    monkeypatch.setattr(live, "append_picks", fake_append)
    assert cli.main(["check"]) == 0
    out = capsys.readouterr().out
    assert "46-47°F" in out and "warm-up: 2" in out and "1 new" in out
    assert str(logged["path"]).replace("\\", "/").endswith("data/paper.csv")


def test_score_command(monkeypatch, capsys):
    from pmscan.weather import live

    seen = {}

    async def fake_score(http, path, now):
        seen["path"] = path
        return 3

    monkeypatch.setattr(live, "score", fake_score)
    assert cli.main(["score"]) == 0
    assert "3 picks scored" in capsys.readouterr().out
    assert str(seen["path"]).replace("\\", "/").endswith("data/paper.csv")

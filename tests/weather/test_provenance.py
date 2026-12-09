import subprocess

from pmscan.rawio import read_json, write_json_atomic
from pmscan.weather import provenance
from pmscan.weather.backtest import assemble, score_days
from test_backtest import STATIONS, build


def _scored(cache, days):
    return score_days(assemble(days, STATIONS, cache)[0])[0]


def test_fingerprint_is_stable_and_moves_with_one_price_file(tmp_path):
    cache = tmp_path / "cache"
    days = build(cache, ["KAAA"] * 40)
    first = provenance.fingerprint(_scored(cache, days))
    assert provenance.fingerprint(_scored(cache, days)) == first
    assert provenance.fingerprint(list(reversed(_scored(cache, days)))) == first  # order doesn't matter

    path = cache / "prices" / "s" / f"{days[35].target}.json"
    body = read_json(path)
    token = days[35].buckets[12].yes_token
    body["history"][token][0]["p"] += 0.001
    write_json_atomic(path, body)
    assert provenance.fingerprint(_scored(cache, days)) != first


def test_git_state_unknown_without_git(monkeypatch, tmp_path):
    def no_git(*a, **k):
        raise FileNotFoundError("git")

    monkeypatch.setattr(subprocess, "run", no_git)
    assert provenance.git_state() == "unknown"


def test_git_state_unknown_outside_a_repo(tmp_path):
    assert provenance.git_state(tmp_path) == "unknown"


def test_git_state_in_this_repo():
    state = provenance.git_state()
    assert state == "unknown" or state.endswith(("(clean)", "(with uncommitted changes)"))


def test_stamp_lines(tmp_path):
    cache = tmp_path / "cache"
    lines = provenance.stamp(_scored(cache, build(cache, ["KAAA"] * 35)), "ecmwf_ifs025", repo=tmp_path)
    text = "\n".join(lines)
    assert "Code: unknown" in text and "Forecast engine: ecmwf_ifs025" in text
    assert '"ADDED_COST": 0.02' in text and '"RUN_LEAD_HOURS": 8' in text
    assert "(4 days)" in text

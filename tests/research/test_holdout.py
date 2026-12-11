import inspect
import json
import warnings
from datetime import date, timedelta

import pytest

from pmscan.research.holdout import (
    REUSED,
    EmbargoWarning,
    HoldoutError,
    HoldoutReuseWarning,
    SealedSplit,
    SplitSpec,
    fix_split,
)
from pmscan.research.synthetic import make_world

DAYS = [date(2026, 4, 1) + timedelta(days=i) for i in range(240)]
SPEC = SplitSpec(holdout_from=date(2026, 10, 15), holdout_every_nth_week=4, validation_from=date(2026, 9, 1))


def holdout_truth(d: date) -> bool:
    """Written out independently of the module: on/after Oct 15, or a week number divisible by 4 counted from the
    Monday 2024-01-01."""
    return d >= date(2026, 10, 15) or ((d - date(2024, 1, 1)).days // 7) % 4 == 0


@pytest.fixture
def paths(tmp_path):
    with pytest.warns(EmbargoWarning):  # interleaved weeks, no embargo
        fix_split(SPEC, tmp_path / "split.json")
    return {"split_path": tmp_path / "split.json", "unlock_path": tmp_path / "UNLOCK_HOLDOUT",
            "access_log": tmp_path / "access.jsonl"}


def search_api(sealed: SealedSplit):
    """Every public callable on the split except holdout_days (and the log reader), so a method added later is
    covered automatically."""
    return [(n, m) for n, m in inspect.getmembers(sealed, callable)
            if not n.startswith("_") and n not in ("holdout_days", "access_log")]


def test_parts_cover_every_day_once(paths):
    s = SealedSplit(**paths)
    train, val = s.train_days(DAYS), s.validation_days(DAYS)
    paths["unlock_path"].write_text("test", encoding="utf-8")
    hold = s.holdout_days(DAYS)
    assert sorted(train + val + hold) == DAYS
    assert set(hold) == {d for d in DAYS if holdout_truth(d)}
    assert all(d < date(2026, 9, 1) for d in train)
    assert all(date(2026, 9, 1) <= d < date(2026, 10, 15) for d in val)
    assert len(hold) > 50 and len(val) > 20 and len(train) > 100


def test_search_api_never_returns_a_holdout_day(paths):
    s = SealedSplit(**paths)
    api = search_api(s)
    assert {n for n, _ in api} >= {"train_days", "validation_days"}
    for name, method in api:
        got = method(DAYS)
        assert not any(holdout_truth(d) for d in got), name


def test_holdout_needs_the_unlock_file(paths):
    s = SealedSplit(**paths)
    with pytest.raises(HoldoutError, match="sealed"):
        s.holdout_days(DAYS)
    paths["unlock_path"].write_text("final test of H1 v1, approved by me", encoding="utf-8")
    assert s.holdout_days(DAYS)


def test_every_access_is_logged(paths):
    s = SealedSplit(**paths)
    for _ in range(2):
        with pytest.raises(HoldoutError):
            s.holdout_days(DAYS)
    paths["unlock_path"].write_text("go", encoding="utf-8")
    s.holdout_days(DAYS)
    log = [json.loads(ln) for ln in paths["access_log"].read_text(encoding="utf-8").splitlines()]
    assert [r["allowed"] for r in log] == [False, False, True]
    assert log[2]["unlock_note"] == "go"
    assert all("ts" in r for r in log)


def test_second_use_is_flagged(paths):
    s = SealedSplit(**paths)
    paths["unlock_path"].write_text("go", encoding="utf-8")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        s.holdout_days(DAYS)  # first use: no warning
    with pytest.warns(HoldoutReuseWarning, match=REUSED):
        s.holdout_days(DAYS)
    log = s.access_log()
    assert "flag" not in log[0]
    assert log[1]["flag"] == REUSED


def test_reuse_is_seen_by_a_fresh_object(paths):
    paths["unlock_path"].write_text("go", encoding="utf-8")
    SealedSplit(**paths).holdout_days(DAYS)
    with pytest.warns(HoldoutReuseWarning):
        SealedSplit(**paths).holdout_days(DAYS)


def test_reuse_is_flagged_after_a_refused_access(paths):
    # review 09, X16: the flag looks at every earlier access, not only the last one
    s = SealedSplit(**paths)
    paths["unlock_path"].write_text("go", encoding="utf-8")
    s.holdout_days(DAYS)  # allowed
    paths["unlock_path"].unlink()
    with pytest.raises(HoldoutError, match="sealed"):
        s.holdout_days(DAYS)  # refused
    paths["unlock_path"].write_text("go again", encoding="utf-8")
    with pytest.warns(HoldoutReuseWarning, match=REUSED):
        s.holdout_days(DAYS)  # allowed again: a reuse, though the access before it was refused
    assert [(r["allowed"], r.get("flag")) for r in s.access_log()] == [(True, None), (False, None), (True, REUSED)]


def test_split_is_fixed_once(tmp_path):
    path = tmp_path / "split.json"
    with pytest.warns(EmbargoWarning):
        fix_split(SPEC, path)
    with pytest.warns(EmbargoWarning):
        fix_split(SPEC, path)  # same split again is fine
    with pytest.raises(HoldoutError, match="different split"):
        fix_split(SplitSpec(holdout_from=date(2026, 11, 1)), path)
    assert SealedSplit(path, tmp_path / "u", tmp_path / "l").validation_days([date(2026, 9, 2)]) == [date(2026, 9, 2)]


def test_no_split_file_raises(tmp_path):
    with pytest.raises(HoldoutError, match="no split"):
        SealedSplit(tmp_path / "missing.json", tmp_path / "u", tmp_path / "l")


def test_nth_week_must_be_at_least_two():
    with pytest.raises(ValueError):
        SplitSpec(holdout_every_nth_week=1)


def test_empty_unlock_note_is_refused(paths):
    s = SealedSplit(**paths)
    for blank in ("", "  \n\t "):
        paths["unlock_path"].write_text(blank, encoding="utf-8")
        with pytest.raises(HoldoutError, match="empty"):
            s.holdout_days(DAYS)
    paths["unlock_path"].write_text("final test of H4.longshot v3", encoding="utf-8")
    assert s.holdout_days(DAYS)
    assert [(r["allowed"], r.get("refused")) for r in s.access_log()] == [
        (False, "empty unlock note"), (False, "empty unlock note"), (True, None)]


def test_access_log_edits_are_detected(paths):
    s = SealedSplit(**paths)
    with pytest.raises(HoldoutError):
        s.holdout_days(DAYS)
    paths["unlock_path"].write_text("go", encoding="utf-8")
    s.holdout_days(DAYS)  # the allowed use, in the middle
    paths["unlock_path"].unlink()
    with pytest.raises(HoldoutError):
        s.holdout_days(DAYS)
    lines = paths["access_log"].read_text(encoding="utf-8").splitlines()
    del lines[1]  # erase the use, so the next one wouldn't be flagged as a reuse
    paths["access_log"].write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(HoldoutError, match="edited"):
        s.access_log()
    paths["unlock_path"].write_text("go again", encoding="utf-8")
    with pytest.raises(HoldoutError, match="edited"):
        s.holdout_days(DAYS)


def test_split_without_holdout_is_refused(tmp_path):
    for spec in ({}, {"validation_from": date(2026, 9, 1)}, {"embargo_days": 3}):
        with pytest.raises(ValueError, match="needs a holdout"):
            SplitSpec(**spec)
    (tmp_path / "split.json").write_text('{"validation_from": "2026-09-01"}', encoding="utf-8")
    with pytest.raises(ValueError, match="needs a holdout"):
        SealedSplit(tmp_path / "split.json", tmp_path / "u", tmp_path / "l")


EMBARGO = SplitSpec(holdout_from=date(2026, 10, 15), holdout_every_nth_week=4, validation_from=date(2026, 9, 1),
                    embargo_days=3)


def embargo_truth(d: date) -> bool:
    return not holdout_truth(d) and any(holdout_truth(d + timedelta(days=k)) for k in range(-3, 4))


def test_embargo_days_are_neither_train_nor_validation(tmp_path):
    fix_split(EMBARGO, tmp_path / "split.json")
    paths = {"split_path": tmp_path / "split.json", "unlock_path": tmp_path / "UNLOCK_HOLDOUT",
             "access_log": tmp_path / "access.jsonl"}
    s = SealedSplit(**paths)
    train, val = set(s.train_days(DAYS)), set(s.validation_days(DAYS))
    paths["unlock_path"].write_text("test", encoding="utf-8")
    hold = set(s.holdout_days(DAYS))
    embargo = {d for d in DAYS if embargo_truth(d)}
    assert len(embargo) > 30
    assert hold == {d for d in DAYS if holdout_truth(d)}
    assert not embargo & (train | val | hold)
    assert train | val | hold | embargo == set(DAYS)
    # the holdout week of Mon 2026-04-20: three days on each side are embargo, the fourth is train
    assert {date(2026, 4, 17), date(2026, 4, 19), date(2026, 4, 27), date(2026, 4, 29)} <= embargo
    assert {date(2026, 4, 16), date(2026, 4, 30)} <= train
    assert SealedSplit(**paths).split_sha != SealedSplit(**{**paths, "split_path": _fixed(tmp_path, SPEC)}).split_sha


def _fixed(tmp_path, spec):
    path = tmp_path / "other" / "split.json"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", EmbargoWarning)
        fix_split(spec, path)
    return path


def test_visible_drops_holdout_rows(tmp_path):
    fix_split(EMBARGO, tmp_path / "split.json")
    s = SealedSplit(tmp_path / "split.json", tmp_path / "u", tmp_path / "l")
    world = make_world(days=240, markets_per_day=2, seed=6)
    v = s.visible(world)
    keep = {d for d in world.days if not holdout_truth(d) and not embargo_truth(d)}
    assert set(v.days) == keep and len(keep) < len(world.days) - 60
    ids = {m.market_id for m in v.markets}
    assert ids == {m.market_id for m in world.markets if m.day in keep}
    for rows in (v.quotes, v.signals, v.outcomes):
        assert rows and {r.market_id for r in rows} <= ids
    assert s.visible(world.days) == sorted(keep)
    assert s.access_log() == []

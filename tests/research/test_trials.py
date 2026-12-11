import hashlib
import itertools
import json
import math
import multiprocessing
import os
from pathlib import Path

import pytest

from pmscan.research import holdout, trials
from pmscan.research.trials import (
    RegistryError,
    TrialRegistry,
    _try_lock,
    benjamini_hochberg,
    family_of,
    git_state,
    significance_bar,
)


def add(reg: TrialRegistry, hypothesis: str = "H2", split: str = "train", **kw) -> dict:
    args = dict(hypothesis=hypothesis, strategy="s", params={"k": 1}, split=split, fingerprint="abc",
                costs={"added": 0.02, "fee_rate": 0.01}, n_bets=10, headline={"profit": -1.0})
    return reg.append(**(args | kw))


def test_append_records_every_field(tmp_path):
    reg = TrialRegistry(tmp_path / "trials.jsonl")
    t = add(reg)
    assert {"trial_id", "hypothesis", "family", "ts", "git_commit", "git_dirty", "strategy", "params", "split",
            "fingerprint", "costs", "n_bets", "headline"} <= set(t)
    assert t["trial_id"] == "T00001"
    assert t["ts"].endswith("+00:00")
    assert reg.trials() == [t]


def test_ids_are_sequential(tmp_path):
    reg = TrialRegistry(tmp_path / "trials.jsonl")
    assert [add(reg)["trial_id"] for _ in range(3)] == ["T00001", "T00002", "T00003"]


def test_appending_never_changes_earlier_bytes(tmp_path):
    path = tmp_path / "trials.jsonl"
    reg = TrialRegistry(path)
    add(reg)
    before = path.read_bytes()
    add(reg, hypothesis="H4")
    assert path.read_bytes().startswith(before)
    assert len(path.read_bytes().splitlines()) == 2


def test_the_only_public_writer_is_append():
    public = {n for n in dir(TrialRegistry) if not n.startswith("_")}
    assert public == {"append", "trials", "counts", "count", "verify", "passes", "head"}


def test_returned_trials_are_copies(tmp_path):
    reg = TrialRegistry(tmp_path / "trials.jsonl")
    add(reg)
    reg.trials()[0]["headline"]["profit"] = 1e9
    assert reg.trials()[0]["headline"]["profit"] == -1.0


@pytest.mark.parametrize("edit", ["change", "drop", "swap"])
def test_edits_outside_the_api_are_detected(tmp_path, edit):
    path = tmp_path / "trials.jsonl"
    reg = TrialRegistry(path)
    for h in ("H2", "H3", "H4"):
        add(reg, hypothesis=h)
    lines = path.read_text(encoding="utf-8").splitlines()
    if edit == "change":
        rec = json.loads(lines[0])
        rec["headline"]["profit"] = 99.0
        lines[0] = json.dumps(rec, sort_keys=True)
    elif edit == "drop":
        del lines[1]
    else:
        lines[1], lines[2] = lines[2], lines[1]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(RegistryError, match="edited"):
        reg.verify()
    with pytest.raises(RegistryError):
        add(reg)


def test_holdout_split_is_refused(tmp_path):
    reg = TrialRegistry(tmp_path / "trials.jsonl")
    with pytest.raises(RegistryError, match="split"):
        add(reg, split="holdout")
    assert reg.trials() == []


def test_counts_per_family(tmp_path):
    reg = TrialRegistry(tmp_path / "trials.jsonl")
    for h in ("H2", "H2", "H2.fast", "H4", "H4.longshot.v2"):
        add(reg, hypothesis=h)
    assert reg.counts() == {"H2": 3, "H4": 2}
    assert reg.count("H2.anything") == 3
    assert reg.count("H5") == 0
    assert family_of("H4.longshot.v2") == "H4"


def test_bar_rises_with_trials():
    bars = [significance_bar(n) for n in (1, 2, 5, 20, 100, 1000)]
    assert bars[0].p_max == pytest.approx(0.05)
    assert bars[0].z_min == pytest.approx(1.6449, abs=1e-4)
    assert all(a.z_min < b.z_min for a, b in zip(bars, bars[1:]))
    assert all(a.p_max > b.p_max for a, b in zip(bars, bars[1:]))
    assert significance_bar(20).p_max == pytest.approx(0.0025)
    with pytest.raises(ValueError):
        significance_bar(0)


def test_benjamini_hochberg():
    # Sorted p: .001 .008 .039 .041 .042 .06 .074 .205; bars at q=.05: .00625 .0125 .01875 .025 ...
    p = [0.039, 0.001, 0.205, 0.008, 0.041, 0.06, 0.042, 0.074]
    assert benjamini_hochberg(p, 0.05) == [False, True, False, True, False, False, False, False]
    # Step-up: a p above its own bar still passes if a later rank passes.
    assert benjamini_hochberg([0.03, 0.04], 0.05) == [True, True]
    assert benjamini_hochberg([0.5, 0.9], 0.05) == [False, False]
    assert benjamini_hochberg([], 0.05) == []


def test_git_state_outside_a_repo(tmp_path):
    assert git_state(tmp_path) == (None, None)


def test_newest_line_edits_are_not_detectable(tmp_path):
    """Documents the limit stated in the module docstring: the chain can't see a change to the last line."""
    path = tmp_path / "trials.jsonl"
    reg = TrialRegistry(path)
    for h in ("H2", "H3"):
        add(reg, hypothesis=h)
    lines = path.read_text(encoding="utf-8").splitlines()
    rec = json.loads(lines[-1])
    rec["headline"]["profit"] = 99.0
    lines[-1] = json.dumps(rec, sort_keys=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert reg.verify() == 2


NAN = math.nan


def test_bh_never_passes_nan():
    # Review 07's table: NaN never passes, ranks last and stays in m = 3 (bars .0167, .0333, .05).
    assert benjamini_hochberg([NAN, 0.001, 0.002], 0.05) == [False, True, True]
    assert benjamini_hochberg([0.001, NAN, 0.002], 0.05) == [True, False, True]
    assert benjamini_hochberg([0.04, NAN, 0.001], 0.05) == [False, False, True]
    assert benjamini_hochberg([0.001, 0.002, NAN], 0.05) == [True, True, False]
    assert benjamini_hochberg([-0.1, 1.5, 0.001], 0.05) == [False, False, True]


def test_bh_does_not_depend_on_input_order():
    # m = 5, bars .01 .02 .03 .04 .05: .001 and .02 pass (.02 at equality), .04 and .3 don't, NaN never does.
    expected = {0.001: True, 0.02: True, 0.04: False, 0.3: False}
    for perm in itertools.permutations([NAN, 0.001, 0.02, 0.04, 0.3]):
        got = benjamini_hochberg(list(perm), 0.05)
        assert got == [False if math.isnan(p) else expected[p] for p in perm], perm


def test_bh_passes_at_equality():
    assert benjamini_hochberg([0.05], 0.05) == [True]
    assert benjamini_hochberg([0.0501], 0.05) == [False]


def test_bad_hypothesis_ids_are_refused(tmp_path):
    reg = TrialRegistry(tmp_path / "trials.jsonl")
    # \u041d is Cyrillic; H04 and H004 would each start a family apart from H4
    for bad in ("H4-a", "h4.a", " H4.a", "", "\u041d4.a", "H4.a\n", "H4 .a", "H4.A", "H04", "H004.a"):
        with pytest.raises(ValueError, match="hypothesis ids"):
            family_of(bad)
        with pytest.raises(ValueError, match="hypothesis ids"):
            add(reg, hypothesis=bad)
    assert reg.trials() == []
    assert [family_of(h) for h in ("H4", "H4.longshot", "H4.longshot.v2", "H12.a_b-c")] == ["H4", "H4", "H4", "H12"]


def test_default_paths_do_not_depend_on_cwd(tmp_path, monkeypatch):
    repo = Path(__file__).resolve().parents[2]
    monkeypatch.chdir(tmp_path)
    assert Path.cwd() != repo
    expected = {
        trials.DEFAULT_PATH: repo / "data" / "research" / "trials.jsonl",
        TrialRegistry().path: repo / "data" / "research" / "trials.jsonl",  # building one touches no file
        holdout.DEFAULT_SPLIT: repo / "data" / "research" / "split.json",
        holdout.DEFAULT_UNLOCK: repo / "data" / "research" / "UNLOCK_HOLDOUT",
        holdout.DEFAULT_ACCESS_LOG: repo / "data" / "research" / "holdout_access.jsonl",
    }
    for got, want in expected.items():
        assert got.is_absolute() and got == want
    assert list(tmp_path.iterdir()) == []  # nothing was written here


def test_family_bar_uses_the_current_count(tmp_path):
    reg = TrialRegistry(tmp_path / "trials.jsonl")
    first = add(reg, hypothesis="H4.a", headline={"p_value": 0.03})["trial_id"]
    assert reg.passes(first)  # 0.03 <= 0.05 / 1
    add(reg, hypothesis="H5", headline={"p_value": 0.9})
    assert reg.passes(first)  # another family doesn't move H4's bar
    add(reg, hypothesis="H4.b", headline={"p_value": 0.5})
    assert not reg.passes(first)  # now judged at 0.05 / 2
    assert reg.trials()[0]["headline"]["p_value"] == 0.03  # the logged line is unchanged
    nan_trial = add(reg, hypothesis="H6", headline={"p_value": NAN})["trial_id"]
    assert not reg.passes(nan_trial)
    with pytest.raises(RegistryError):
        reg.passes("T99999")


# ---- several writers, and writers that die ----
# The workers run in spawned processes, which import them from this module by name.

def append_ten(path, start) -> None:
    reg = TrialRegistry(path)
    start.wait(60)  # all four begin together
    for _ in range(10):
        add(reg)


def die_holding_the_lock(path, held, go) -> None:
    lock = TrialRegistry(path)._chain.locked()
    lock.__enter__()
    held.set()
    go.wait(60)
    os._exit(1)  # no cleanup, no unlock: like a killed process


def test_concurrent_appends_keep_the_chain(tmp_path):
    path = tmp_path / "trials.jsonl"
    ctx = multiprocessing.get_context("spawn")
    start = ctx.Barrier(4)
    procs = [ctx.Process(target=append_ten, args=(path, start), daemon=True) for _ in range(4)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(120)
    assert [p.exitcode for p in procs] == [0, 0, 0, 0]
    reg = TrialRegistry(path)
    assert len(path.read_bytes().splitlines()) == 40
    assert reg.verify() == 40
    assert [t["trial_id"] for t in reg.trials()] == [f"T{i:05d}" for i in range(1, 41)]


def test_half_written_line_raises_registry_error(tmp_path):
    path = tmp_path / "trials.jsonl"
    reg = TrialRegistry(path)
    add(reg)
    with open(path, "ab") as f:
        f.write(b'{"trial_id": "T0000')  # a write cut off by a crash
    for call in (reg.verify, reg.trials, reg.head, lambda: add(reg)):
        with pytest.raises(RegistryError, match="line 2"):
            call()


def test_head_is_the_last_line_hash(tmp_path):
    path = tmp_path / "trials.jsonl"
    reg = TrialRegistry(path)
    assert reg.head() == ""
    add(reg)
    add(reg, hypothesis="H3")
    last = path.read_bytes().splitlines()[-1]
    assert reg.head() == hashlib.sha256(last).hexdigest()
    assert add(reg)["prev"] == hashlib.sha256(last).hexdigest()


def test_lock_is_released_when_a_writer_dies(tmp_path):
    path = tmp_path / "trials.jsonl"
    lock = tmp_path / "trials.jsonl.lock"
    ctx = multiprocessing.get_context("spawn")
    held, go = ctx.Event(), ctx.Event()
    p = ctx.Process(target=die_holding_the_lock, args=(path, held, go), daemon=True)
    p.start()
    assert held.wait(60)
    with open(lock, "a+b") as f:
        holding = not _try_lock(f)  # the writer holds it
    go.set()
    assert holding
    p.join(60)
    assert p.exitcode == 1
    assert lock.exists()  # the side file stays behind, and doesn't block
    assert add(TrialRegistry(path))["trial_id"] == "T00001"


def start(reg: TrialRegistry, hypothesis: str = "H2") -> str:
    """The harness's first line for a trial (private: only the harness writes these)."""
    return reg._start(hypothesis=hypothesis, strategy="s", params={}, split="train", fingerprint="abc",
                      costs={"added": 0.02, "fee_rate": 0.01})["trial_id"]


def test_interleaved_start_and_finish_lines_merge_by_id(tmp_path):
    # review 09, X7: two workers' start lines, then the first one's finish line
    reg = TrialRegistry(tmp_path / "trials.jsonl")
    a, b = start(reg), start(reg, "H3")
    reg._finish(a, status="done", n_bets=3, headline={"p_value": 0.5})
    assert {t["trial_id"]: t["status"] for t in reg.trials()} == {a: "done", b: "started"}
    reg._finish(b, status="raised: ValueError")
    first, second = reg.trials()
    assert (first["trial_id"], first["status"], first["n_bets"], first["headline"]) == (a, "done", 3, {"p_value": 0.5})
    assert (second["trial_id"], second["family"], second["status"], second["headline"]) == (
        b, "H3", "raised: ValueError", None)


def test_a_trial_finishes_once(tmp_path):
    # review 09, X5: a second finish line would overwrite the first result
    path = tmp_path / "trials.jsonl"
    reg = TrialRegistry(path)
    a = start(reg)
    reg._finish(a, status="done", n_bets=3, headline={"p_value": 0.9})
    with pytest.raises(RegistryError, match="already finished"):
        reg._finish(a, status="done", n_bets=3, headline={"p_value": 0.001})
    appended = add(reg)["trial_id"]
    with pytest.raises(RegistryError, match="wasn't started by the harness"):
        reg._finish(appended, status="done", n_bets=3, headline={"p_value": 0.001})
    assert len(path.read_bytes().splitlines()) == 3
    assert [t["headline"] for t in reg.trials()] == [{"p_value": 0.9}, {"profit": -1.0}]


def test_verify_rejects_a_line_without_prev(tmp_path):
    path = tmp_path / "trials.jsonl"
    reg = TrialRegistry(path)
    add(reg)
    rec = json.loads(path.read_text(encoding="utf-8"))
    del rec["prev"]  # the first line's prev is "", and a missing one isn't the same thing
    path.write_text(json.dumps(rec, sort_keys=True) + "\n", encoding="utf-8")
    with pytest.raises(RegistryError, match="line 1"):
        reg.verify()


def test_pins_are_checked_inside_the_lock(tmp_path, monkeypatch):
    # Review 11, Q (N10b): read outside the lock, two workers starting a family's first trials at once with
    # different settings could both get in. While the pins are checked, a second handle can't take the lock.
    reg = TrialRegistry(tmp_path / "trials.jsonl")
    lock = tmp_path / "trials.jsonl.lock"
    check, held = trials._check_pinned, []

    def check_while_locked(*args, **kwargs):
        with open(lock, "a+b") as f:
            free = _try_lock(f)
            if free:
                trials._unlock(f)
        held.append(not free)
        return check(*args, **kwargs)

    monkeypatch.setattr(trials, "_check_pinned", check_while_locked)
    add(reg, "H2")
    start(reg, "H2")
    with pytest.raises(RegistryError, match="costs"):
        add(reg, "H2.b", costs={"added": 0.0, "fee_rate": 0.0})
    assert held == [True, True, True]
    assert reg.counts() == {"H2": 2}

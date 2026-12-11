"""The trial registry: every run of a strategy against data, kept in an append-only JSONL file.

Testing many variants on the same data guarantees some look good by luck. The registry makes the number of tries
visible, so the significance bar can rise with it. The public way to write is `append`, one complete trial per line.
The harness writes a trial in two lines instead: a "start" line before the strategy sees any data, which counts toward
the family from then on, and a "finish" line with the result or the exception that ended the run. A run that is
killed leaves only its start line, and still counts.

Each line carries the hash of the line before it, so editing, deleting or reordering earlier lines by hand, or with a
tool that doesn't recompute the hashes, is detected, and the next append refuses to run. The chain has no secret: a
tool that rewrites the file and recomputes every hash passes `verify`, and changing or dropping the newest lines can't
be seen from the file alone. Writing `head()` (the last line's hash) somewhere else from time to time, a commit
message for example, is what makes those visible.

Reads and appends hold an OS lock on a side file (`trials.jsonl.lock`), so parallel search workers can share one log.
The OS drops the lock when its process dies, so a writer killed mid-way never blocks the next; the side file itself
staying behind is harmless.
"""

import hashlib
import json
import numbers
import os
import re
import subprocess
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from scipy.stats import norm

# The repo's data/research, wherever Python was started from: a notebook in another folder still adds to the same
# log, the same split and the same count.
RESEARCH_DIR = Path(__file__).resolve().parents[3] / "data" / "research"
DEFAULT_PATH = RESEARCH_DIR / "trials.jsonl"
ALPHA = 0.05  # the family-wise error rate every bar is set at; fixed, so it can't be loosened per run
# H4, H4.longshot, H4.longshot.v2; no leading zeros, so H04 and H004 aren't families of their own (H0 is fine)
HYPOTHESIS_ID = re.compile(r"H(0|[1-9][0-9]*)(\.[a-z0-9_-]+)*")
SPLITS = ("train", "validation")  # never "holdout": the holdout isn't searched on
DONE = "done"
LOCK_TIMEOUT = 30.0  # seconds to wait for another writer before giving up
STARTED = "started"  # a start line with no finish line: the run was killed, or is still going


class RegistryError(Exception):
    """The trial log was edited outside the API, or a trial was refused."""


def family_of(hypothesis: str) -> str:
    """Hypothesis family: the id up to the first dot ("H4.longshot" -> "H4"). Trials count per family, so ids have
    one spelling: "H", a number without leading zeros, then dot-separated parts in lowercase ASCII letters, digits,
    "_" or "-"."""
    if type(hypothesis) is not str or not HYPOTHESIS_ID.fullmatch(hypothesis):
        raise ValueError(f"hypothesis ids look like H4 or H4.longshot (H, digits, then lowercase dot-separated "
                         f"parts), got {hypothesis!r}")
    return hypothesis.split(".")[0]


def git_state(cwd: Path | None = None) -> tuple[str | None, bool | None]:
    """(commit, dirty) of the repo at cwd, or (None, None) if there's no repo or no git."""
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=cwd, capture_output=True, text=True, timeout=10)
        status = subprocess.run(["git", "status", "--porcelain"], cwd=cwd, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None, None
    if commit.returncode or status.returncode:
        return None, None
    return commit.stdout.strip(), bool(status.stdout.strip())


def _hash(line: str) -> str:
    return hashlib.sha256(line.encode("utf-8")).hexdigest()


class _Chain:
    """An append-only JSONL file in which every line carries the hash of the line before it. The trial log and the
    holdout access log both use it; `error` is the exception each raises when its chain is broken."""

    def __init__(self, path: Path, error: type[Exception] = RegistryError):
        self.path = Path(path)
        self.error = error

    @contextmanager
    def locked(self):
        """Hold the log's OS lock (on a side file) for a read, or a read-check-append. Not reentrant."""
        lock = self.path.with_name(self.path.name + ".lock")
        lock.parent.mkdir(parents=True, exist_ok=True)
        with open(lock, "a+b") as f:
            deadline = time.monotonic() + LOCK_TIMEOUT
            while not _try_lock(f):
                if time.monotonic() > deadline:
                    raise self.error(f"another process has held {lock} for over {LOCK_TIMEOUT:g}s")
                time.sleep(0.005)
            try:
                yield
            finally:
                _unlock(f)

    def lines(self) -> list[str]:
        if not self.path.exists():
            return []
        try:
            text = self.path.read_bytes().decode("utf-8")
        except UnicodeDecodeError as e:
            raise self.error(f"{self.path} isn't UTF-8 ({e}); the log was edited or damaged") from e
        return [ln for ln in text.splitlines() if ln.strip()]

    def checked(self) -> list[str]:
        """The lines, after checking that each is a whole record and follows the one before it."""
        lines = self.lines()
        prev = ""
        for i, line in enumerate(lines):
            try:
                rec = json.loads(line)
            except ValueError as e:
                raise self.error(f"{self.path}: line {i + 1} isn't a whole JSON record ({e}); a write was cut off "
                                 "or the log was edited") from e
            if not isinstance(rec, dict) or rec.get("prev") != prev:
                raise self.error(f"{self.path}: line {i + 1} doesn't follow the line before it; the log was edited")
            prev = _hash(line)
        return lines

    def write(self, lines: list[str], rec: dict) -> dict:
        """Append `rec` after `lines` (the checked lines), chained to the last of them; returns it as written."""
        rec["prev"] = _hash(lines[-1]) if lines else ""
        line = json.dumps(rec, sort_keys=True, default=str)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "ab") as f:
            f.write((line + "\n").encode("utf-8"))
        return json.loads(line)


class TrialRegistry:
    def __init__(self, path: Path = DEFAULT_PATH):
        self.path = Path(path)
        self._chain = _Chain(self.path)

    def verify(self) -> int:
        """Check the hash chain. Returns the number of trials; raises RegistryError if any line was changed,
        removed or reordered, or is cut off."""
        with self._chain.locked():
            return len(_merge(self._chain.checked()))

    def head(self) -> str:
        """The hash of the last line ("" for an empty log). Keep it somewhere else (a commit message, say): a log
        whose newest lines were dropped, or that was rewritten with recomputed hashes, won't have it any more."""
        with self._chain.locked():
            lines = self._chain.checked()
        return _hash(lines[-1]) if lines else ""

    def _new_trial(self, record: str, hypothesis: str, strategy: str, params: dict, split: str, fingerprint: str,
                   costs: dict, extra: dict) -> dict:
        family = family_of(hypothesis)
        if split not in SPLITS:
            raise RegistryError(f"split must be one of {SPLITS}, got {split!r}")
        with self._chain.locked():
            lines = self._chain.checked()
            trials = _merge(lines)
            _check_pinned(trials, family, {"split_sha": extra.get("split_sha"),
                                           "max_quote_age": extra.get("max_quote_age"), "costs": costs})
            commit, dirty = git_state(Path(__file__).resolve().parent)  # the repo of the code that ran
            rec = {
                "record": record,
                "trial_id": f"T{len(trials) + 1:05d}",
                "hypothesis": hypothesis,
                "family": family,
                "ts": _now(),
                "git_commit": commit,
                "git_dirty": dirty,
                "strategy": strategy,
                "params": params,
                "split": split,
                "fingerprint": fingerprint,
                "costs": costs,
                "log_path": str(self.path.resolve()),
            } | extra
            return self._chain.write(lines, rec)

    def append(self, *, hypothesis: str, strategy: str, params: dict, split: str, fingerprint: str,
               costs: dict, n_bets: int, headline: dict) -> dict:
        """Add one complete trial in one line and return it as written."""
        extra = {"status": DONE, "n_bets": n_bets, "headline": headline}
        return self._new_trial("trial", hypothesis, strategy, params, split, fingerprint, costs, extra)

    def _start(self, *, hypothesis: str, strategy: str, params: dict, split: str, fingerprint: str, costs: dict,
               **extra) -> dict:
        """The harness's first line for a trial, written before the strategy sees any data. It counts from now."""
        return self._new_trial("start", hypothesis, strategy, params, split, fingerprint, costs, extra)

    def _finish(self, trial_id: str, *, status: str, n_bets: int | None = None, headline: dict | None = None) -> dict:
        """The harness's second line: how the trial ended (DONE with its numbers, or "raised: <type>")."""
        with self._chain.locked():
            lines = self._chain.checked()
            trial = next((t for t in _merge(lines) if t["trial_id"] == trial_id), None)
            if trial is None or trial["record"] != "start":
                raise RegistryError(f"{trial_id} wasn't started by the harness")
            if trial["status"] != STARTED:
                raise RegistryError(f"{trial_id} already finished ({trial['status']})")
            rec = {"record": "finish", "trial_id": trial_id, "ts": _now(), "status": status, "n_bets": n_bets,
                   "headline": headline}
            return self._chain.write(lines, rec)

    def trials(self) -> list[dict]:
        """Every trial, oldest first, one dict each with a `status`: DONE, "raised: <type>", or STARTED for a run
        that never finished (killed, or still running). Raises RegistryError if the log was edited. Fresh copies;
        changing them changes nothing on disk."""
        with self._chain.locked():
            return _merge(self._chain.checked())

    def counts(self) -> dict[str, int]:
        """Trials per hypothesis family, counting every trial that started."""
        out: dict[str, int] = {}
        for t in self.trials():
            out[t["family"]] = out.get(t["family"], 0) + 1
        return out

    def count(self, hypothesis: str) -> int:
        """Trials so far in this hypothesis's family."""
        return self.counts().get(family_of(hypothesis), 0)

    def passes(self, trial_id: str) -> bool:
        """Whether a trial passes the bar its family is at now: Bonferroni at ALPHA over every trial the family has
        started so far, this one and later ones included. The bar printed when a trial ran used the count at that
        time; a family's best is judged by this one. A trial that didn't finish, has no p-value, or whose placebo
        was flagged doesn't pass."""
        trials = self.trials()
        t = next((x for x in trials if x["trial_id"] == trial_id), None)
        if t is None:
            raise RegistryError(f"{self.path} has no trial {trial_id}")
        headline = t.get("headline") or {}
        p = headline.get("p_value")
        if t["status"] != DONE or not _is_p(p) or headline.get("placebo_problem"):
            return False
        n = sum(x["family"] == t["family"] for x in trials)
        return p <= significance_bar(n).p_max


if os.name == "nt":
    import msvcrt

    def _try_lock(f) -> bool:
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True

    def _unlock(f) -> None:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _try_lock(f) -> bool:
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True

    def _unlock(f) -> None:
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)


PINNED = ("split_sha", "max_quote_age", "costs")  # fixed for a family by its first trial that records them


def _check_pinned(trials: list[dict], family: str, values: dict) -> None:
    """A family's split, quote age limit and costs can't change after it has searched: widening the quote age
    lets stale (already moved) prices fill, and a family whose trials ran on different terms can't be compared.
    An earlier trial without the field (an older log) isn't compared."""
    for t in trials:
        if t["family"] != family:
            continue
        for key in PINNED:
            if t.get(key) not in (None, values.get(key)):
                raise RegistryError(f"{family} was run with {key} {str(t[key])[:40]} ({t['trial_id']}), this run uses "
                                    f"{str(values.get(key))[:40]}: a family's {key} can't change after it has "
                                    "searched")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _merge(lines: list[str]) -> list[dict]:
    """One dict per trial: a one-line trial as written, or a start line with its finish line's fields on top."""
    trials: dict[str, dict] = {}
    for line in lines:
        rec = json.loads(line)
        kind = rec.get("record", "trial")
        if kind == "finish":
            t = trials.get(rec["trial_id"])
            if t is not None:
                t.update(status=rec["status"], n_bets=rec["n_bets"], headline=rec["headline"],
                         finished_ts=rec["ts"])
        elif kind == "start":
            trials[rec["trial_id"]] = rec | {"status": STARTED}
        else:
            trials[rec["trial_id"]] = rec
    return list(trials.values())


@dataclass(frozen=True)
class Bar:
    n_trials: int
    alpha: float
    p_max: float  # a single trial's one-sided p-value must be at or below this
    z_min: float  # the same bar as a z-score


def significance_bar(n_trials: int, alpha: float = ALPHA) -> Bar:
    """Bonferroni bar for the best of `n_trials` tries: each trial is judged at alpha / n_trials (one-sided).

    Assumes nothing about how the trials relate, so it holds even when they're variants of one idea. The price is
    that it's conservative when trials are strongly correlated (they usually are), so it can miss a real edge.
    Use it as the bar for "the best variant of a family"; use benjamini_hochberg for many separate cells."""
    if n_trials < 1:
        raise ValueError("n_trials must be at least 1")
    p_max = alpha / n_trials
    return Bar(n_trials, alpha, p_max, float(norm.isf(p_max)))


def benjamini_hochberg(pvalues: list[float], q: float = 0.05) -> list[bool]:
    """Which p-values pass at false discovery rate q (Benjamini-Hochberg step-up).

    Controls the expected share of false passes among all passes at q when the tests are independent or positively
    dependent (for example overlapping cells of one calibration study). It doesn't hold under arbitrary negative
    dependence. Fits a study of many cells better than Bonferroni, which guards against even one false pass.

    A p-value that is NaN (a cell with no bets) or outside [0, 1] never passes. It's ranked last and still counts in
    m: every pre-registered cell is a test, whether or not it produced a number."""
    m = len(pvalues)
    valid = [_is_p(p) for p in pvalues]
    order = sorted(range(m), key=lambda i: (not valid[i], float(pvalues[i]) if valid[i] else 0.0, i))
    k = 0
    for rank, i in enumerate(order, start=1):
        if valid[i] and float(pvalues[i]) <= rank / m * q:
            k = rank
    passed = [False] * m
    for i in order[:k]:
        passed[i] = True
    return passed


def _is_p(p) -> bool:
    """A number from 0 to 1, including numpy floats (as numbers.Real). NaN, bools and anything else are not."""
    return isinstance(p, numbers.Real) and not isinstance(p, bool) and 0.0 <= float(p) <= 1.0  # False for NaN

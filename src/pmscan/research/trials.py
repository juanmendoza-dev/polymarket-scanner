"""The trial registry: every run of a strategy against data, kept in an append-only JSONL file.

Testing many variants on the same data guarantees some look good by luck. The registry makes the number of tries
visible, so the significance bar can rise with it. The only way to write through this API is `append`. Each line
carries the hash of the line before it, so editing, deleting or reordering earlier lines (by hand or by another tool)
is detected and the next append refuses to run. Changing or dropping the newest lines can't be seen from the file
alone; keeping a copy of the log (or committing its last line's hash) somewhere else is what covers that.
"""

import hashlib
import json
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from scipy.stats import norm

DEFAULT_PATH = Path("data/research/trials.jsonl")
SPLITS = ("train", "validation")  # never "holdout": the holdout isn't searched on


class RegistryError(Exception):
    """The trial log was edited outside the API, or a trial was refused."""


def family_of(hypothesis: str) -> str:
    """Hypothesis family: the id up to the first dot ("H4.longshot" -> "H4"). Trials count per family."""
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


class TrialRegistry:
    def __init__(self, path: Path = DEFAULT_PATH):
        self.path = Path(path)

    def _lines(self) -> list[str]:
        if not self.path.exists():
            return []
        return [ln for ln in self.path.read_bytes().decode("utf-8").splitlines() if ln.strip()]

    def verify(self) -> int:
        """Check the hash chain. Returns the number of trials; raises RegistryError if any line was changed,
        removed or reordered."""
        prev = ""
        for i, line in enumerate(self._lines()):
            rec = json.loads(line)
            if rec.get("prev") != prev:
                raise RegistryError(f"{self.path}: line {i + 1} doesn't follow the line before it; the log was edited")
            prev = _hash(line)
        return len(self._lines())

    def append(self, *, hypothesis: str, strategy: str, params: dict, split: str, fingerprint: str,
               costs: dict, n_bets: int, headline: dict) -> dict:
        """Add one trial and return it as written."""
        if split not in SPLITS:
            raise RegistryError(f"split must be one of {SPLITS}, got {split!r}")
        n = self.verify()
        lines = self._lines()
        commit, dirty = git_state(Path(__file__).resolve().parent)  # the repo of the code that ran
        rec = {
            "trial_id": f"T{n + 1:05d}",
            "hypothesis": hypothesis,
            "family": family_of(hypothesis),
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "git_commit": commit,
            "git_dirty": dirty,
            "strategy": strategy,
            "params": params,
            "split": split,
            "fingerprint": fingerprint,
            "costs": costs,
            "n_bets": n_bets,
            "headline": headline,
            "prev": _hash(lines[-1]) if lines else "",
        }
        line = json.dumps(rec, sort_keys=True, default=str)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "ab") as f:
            f.write((line + "\n").encode("utf-8"))
        return json.loads(line)

    def trials(self) -> list[dict]:
        """Every trial, oldest first (fresh copies; changing them changes nothing on disk)."""
        return [json.loads(ln) for ln in self._lines()]

    def counts(self) -> dict[str, int]:
        """Trials per hypothesis family."""
        out: dict[str, int] = {}
        for t in self.trials():
            out[t["family"]] = out.get(t["family"], 0) + 1
        return out

    def count(self, hypothesis: str) -> int:
        """Trials so far in this hypothesis's family."""
        return self.counts().get(family_of(hypothesis), 0)


@dataclass(frozen=True)
class Bar:
    n_trials: int
    alpha: float
    p_max: float  # a single trial's one-sided p-value must be at or below this
    z_min: float  # the same bar as a z-score


def significance_bar(n_trials: int, alpha: float = 0.05) -> Bar:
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
    dependence. Fits a study of many cells better than Bonferroni, which guards against even one false pass."""
    m = len(pvalues)
    order = sorted(range(m), key=lambda i: pvalues[i])
    k = 0
    for rank, i in enumerate(order, start=1):
        if pvalues[i] <= rank / m * q:
            k = rank
    passed = [False] * m
    for i in order[:k]:
        passed[i] = True
    return passed

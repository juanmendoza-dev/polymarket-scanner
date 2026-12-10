"""The sealed holdout: dates that no search touches until the user unlocks them by hand, once.

The split (which target dates are train, validation or holdout) is written to a file once and can't be changed
through the API. Search code gets only `train_days` and `validation_days`. `holdout_days` raises unless the
unlock file exists, and every call to it, allowed or refused, is appended to an access log. A second allowed use
still works but is flagged in the log and warned about: a holdout looked at twice has started to become training
data.
"""

import json
import warnings
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Iterable

from pmscan.research.trials import RESEARCH_DIR

DEFAULT_SPLIT = RESEARCH_DIR / "split.json"
DEFAULT_UNLOCK = RESEARCH_DIR / "UNLOCK_HOLDOUT"  # created by the user by hand, never by code
DEFAULT_ACCESS_LOG = RESEARCH_DIR / "holdout_access.jsonl"
WEEK_EPOCH = date(2024, 1, 1)  # a Monday; "every Nth week" counts whole weeks from here
REUSED = "holdout already used once"


class HoldoutError(Exception):
    """The holdout is locked, or the split can't be changed."""


class HoldoutReuseWarning(UserWarning):
    pass


@dataclass(frozen=True)
class SplitSpec:
    """Which target dates go where. A date is holdout if it's on or after holdout_from, or falls in every Nth
    week; otherwise validation if on or after validation_from; otherwise train."""

    holdout_from: date | None = None
    holdout_every_nth_week: int | None = None
    validation_from: date | None = None

    def __post_init__(self):
        if self.holdout_every_nth_week is not None and self.holdout_every_nth_week < 2:
            raise ValueError("holdout_every_nth_week must be at least 2")


def _part(spec: SplitSpec, day: date) -> str:
    if spec.holdout_from is not None and day >= spec.holdout_from:
        return "holdout"
    n = spec.holdout_every_nth_week
    if n is not None and ((day - WEEK_EPOCH).days // 7) % n == 0:
        return "holdout"
    if spec.validation_from is not None and day >= spec.validation_from:
        return "validation"
    return "train"


def _to_json(spec: SplitSpec) -> dict:
    return {k: (v.isoformat() if isinstance(v, date) else v) for k, v in asdict(spec).items()}


def _from_json(d: dict) -> SplitSpec:
    return SplitSpec(
        holdout_from=date.fromisoformat(d["holdout_from"]) if d.get("holdout_from") else None,
        holdout_every_nth_week=d.get("holdout_every_nth_week"),
        validation_from=date.fromisoformat(d["validation_from"]) if d.get("validation_from") else None,
    )


def fix_split(spec: SplitSpec, path: Path = DEFAULT_SPLIT) -> None:
    """Write the split once. Writing the same split again is fine; a different one raises, because moving the
    holdout after searching lets searched dates into it."""
    path = Path(path)
    if path.exists():
        if _from_json(json.loads(path.read_text(encoding="utf-8"))) != spec:
            raise HoldoutError(f"{path} already fixes a different split; it can't be changed through the API")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_to_json(spec), indent=2) + "\n", encoding="utf-8")


class SealedSplit:
    def __init__(self, split_path: Path = DEFAULT_SPLIT, unlock_path: Path = DEFAULT_UNLOCK,
                 access_log: Path = DEFAULT_ACCESS_LOG):
        split_path = Path(split_path)
        self.split_path = split_path
        if not split_path.exists():
            raise HoldoutError(f"no split fixed at {split_path}; call fix_split first")
        self._spec = _from_json(json.loads(split_path.read_text(encoding="utf-8")))
        self._unlock = Path(unlock_path)
        self._log = Path(access_log)

    def _pick(self, days: Iterable[date], part: str) -> list[date]:
        return sorted({d for d in days if _part(self._spec, d) == part})

    def train_days(self, days: Iterable[date]) -> list[date]:
        return self._pick(days, "train")

    def validation_days(self, days: Iterable[date]) -> list[date]:
        return self._pick(days, "validation")

    def holdout_days(self, days: Iterable[date]) -> list[date]:
        """Holdout dates, only if the user created the unlock file. Every call is logged."""
        days = list(days)
        allowed = self._unlock.exists()
        used_before = any(r.get("allowed") for r in self.access_log())
        entry = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "allowed": allowed}
        if allowed:
            entry["unlock_note"] = self._unlock.read_text(encoding="utf-8", errors="replace").strip()[:200]
            if used_before:
                entry["flag"] = REUSED
        self._append(entry)
        if not allowed:
            raise HoldoutError(f"the holdout is sealed; only the user unlocks it by creating {self._unlock}")
        if used_before:
            warnings.warn(f"{REUSED}: results on it are no longer a clean test", HoldoutReuseWarning, stacklevel=2)
        return self._pick(days, "holdout")

    def access_log(self) -> list[dict]:
        if not self._log.exists():
            return []
        return [json.loads(ln) for ln in self._log.read_text(encoding="utf-8").splitlines() if ln.strip()]

    def _append(self, entry: dict) -> None:
        self._log.parent.mkdir(parents=True, exist_ok=True)
        with open(self._log, "ab") as f:
            f.write((json.dumps(entry, sort_keys=True) + "\n").encode("utf-8"))

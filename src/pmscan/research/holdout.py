"""The sealed holdout: dates that no search touches until the user unlocks them by hand, once.

The split (which target dates are train, validation, holdout or embargo) is written to a file once and can't be
changed through the API, and every trial records its hash, so a family can't move to another split later. Search
code gets only `train_days`, `validation_days` and `visible`, which never return holdout or embargo dates. Data
adapters build their Dataset through `visible`, so holdout rows never sit in memory next to a search.
`holdout_days` raises unless the unlock file holds a note saying why, and every call to it, allowed or refused, is
appended to a hash-chained access log. A second allowed use still works but is flagged in the log and warned about:
a holdout looked at twice has started to become training data.
"""

import hashlib
import json
import warnings
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

from pmscan.research.strategy import Dataset
from pmscan.research.trials import RESEARCH_DIR, _Chain

DEFAULT_SPLIT = RESEARCH_DIR / "split.json"
DEFAULT_UNLOCK = RESEARCH_DIR / "UNLOCK_HOLDOUT"  # created by the user by hand, never by code
DEFAULT_ACCESS_LOG = RESEARCH_DIR / "holdout_access.jsonl"
WEEK_EPOCH = date(2024, 1, 1)  # a Monday; "every Nth week" counts whole weeks from here
REUSED = "holdout already used once"


class HoldoutError(Exception):
    """The holdout is locked, or the split can't be changed."""


class HoldoutReuseWarning(UserWarning):
    pass


class EmbargoWarning(UserWarning):
    """A split with holdout weeks between search weeks and no embargo days around them."""


@dataclass(frozen=True)
class SplitSpec:
    """Which target dates go where. A date is holdout if it's on or after holdout_from, or falls in every Nth
    week. A date within embargo_days of a holdout date is embargo: neither train nor validation, so neighbouring
    dates that share the holdout's weather (or trade during it) don't leak into the search. Otherwise validation if
    on or after validation_from, otherwise train. A split must have a holdout."""

    holdout_from: date | None = None
    holdout_every_nth_week: int | None = None
    validation_from: date | None = None
    embargo_days: int = 0

    def __post_init__(self):
        if self.holdout_from is None and self.holdout_every_nth_week is None:
            raise ValueError("a split needs a holdout: set holdout_from, holdout_every_nth_week, or both")
        if self.holdout_every_nth_week is not None and self.holdout_every_nth_week < 2:
            raise ValueError("holdout_every_nth_week must be at least 2")
        if type(self.embargo_days) is not int or self.embargo_days < 0:
            raise ValueError(f"embargo_days must be a whole number of days, 0 or more, got {self.embargo_days!r}")


def _is_holdout(spec: SplitSpec, day: date) -> bool:
    if spec.holdout_from is not None and day >= spec.holdout_from:
        return True
    n = spec.holdout_every_nth_week
    return n is not None and ((day - WEEK_EPOCH).days // 7) % n == 0


def _part(spec: SplitSpec, day: date) -> str:
    if _is_holdout(spec, day):
        return "holdout"
    e = spec.embargo_days
    if any(_is_holdout(spec, day + timedelta(days=k)) for k in range(-e, e + 1)):
        return "embargo"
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
        embargo_days=d.get("embargo_days", 0),
    )


def spec_sha(spec: SplitSpec) -> str:
    """Hash of the split itself (not of the file's bytes, which differ in line endings between machines)."""
    return hashlib.sha256(json.dumps(_to_json(spec), sort_keys=True).encode("utf-8")).hexdigest()


def fix_split(spec: SplitSpec, path: Path = DEFAULT_SPLIT) -> None:
    """Write the split once. Writing the same split again is fine; a different one raises, because moving the
    holdout after searching lets searched dates into it. Warns when holdout weeks sit between search weeks with
    embargo_days 0: the days next to a holdout week share its weather, and a decision a few days before its target
    date trades during the holdout week."""
    if spec.holdout_every_nth_week is not None and spec.embargo_days == 0:
        warnings.warn("holdout weeks are interleaved with search weeks and embargo_days is 0, so neighbouring days "
                      "can leak into the search; set embargo_days to at least the longest decision lead (7 for H4)",
                      EmbargoWarning, stacklevel=2)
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
        self._log = _Chain(access_log, HoldoutError)

    @property
    def split_sha(self) -> str:
        """Every trial records this; a family's trials must all have the same one."""
        return spec_sha(self._spec)

    def _pick(self, days: Iterable[date], *parts: str) -> list[date]:
        return sorted({d for d in days if _part(self._spec, d) in parts})

    def visible(self, data):
        """What search code may load: everything but holdout and embargo dates. Given a Dataset, returns the
        Dataset cut to train and validation dates (adapters build theirs through this, so holdout rows are never
        in memory); given dates, returns the train and validation dates among them."""
        if isinstance(data, Dataset):
            return data.restrict(self.visible(data.days))
        return self._pick(data, "train", "validation")

    def train_days(self, days: Iterable[date]) -> list[date]:
        return self._pick(days, "train")

    def validation_days(self, days: Iterable[date]) -> list[date]:
        return self._pick(days, "validation")

    def holdout_days(self, days: Iterable[date]) -> list[date]:
        """Holdout dates, only if the user created the unlock file and wrote in it why. Every call is logged."""
        days = list(days)
        note = (self._unlock.read_text(encoding="utf-8", errors="replace").strip()
                if self._unlock.exists() else None)
        allowed = bool(note)
        with self._log.locked():
            lines = self._log.checked()
            used_before = any(json.loads(ln).get("allowed") for ln in lines)
            entry = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "allowed": allowed}
            if allowed:
                entry["unlock_note"] = note[:200]
                if used_before:
                    entry["flag"] = REUSED
            elif note is not None:
                entry["refused"] = "empty unlock note"
            self._log.write(lines, entry)
        if note == "":
            raise HoldoutError(f"{self._unlock} is empty; the user writes in it why the holdout is being opened")
        if not allowed:
            raise HoldoutError(f"the holdout is sealed; only the user unlocks it by creating {self._unlock}")
        if used_before:
            warnings.warn(f"{REUSED}: results on it are no longer a clean test", HoldoutReuseWarning, stacklevel=2)
        return self._pick(days, "holdout")

    def access_log(self) -> list[dict]:
        """Every access so far, after checking the log's hash chain (HoldoutError if a line was edited, removed or
        reordered)."""
        with self._log.locked():
            return [json.loads(ln) for ln in self._log.checked()]

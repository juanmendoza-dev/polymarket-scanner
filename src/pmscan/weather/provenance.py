"""What produced a summary.md: the code version, the forecast engine, the rule's constants and a fingerprint of
the exact sample. Two summaries with the same stamp came from the same code and the same data."""

import hashlib
import json
import subprocess
from pathlib import Path

from pmscan.weather import rule
from pmscan.weather.backtest import Scored

REPO = Path(__file__).resolve().parents[3]


def _git(*args: str, repo: Path) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True,
                          timeout=10).stdout.strip()


def git_state(repo: Path = REPO) -> str:
    try:
        commit = _git("rev-parse", "--short=12", "HEAD", repo=repo)
        dirty = bool(_git("status", "--porcelain", "--untracked-files=no", repo=repo))
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return f"{commit} ({'with uncommitted changes' if dirty else 'clean'})"


def rule_constants() -> dict:
    return {k: getattr(rule, k) for k in sorted(dir(rule)) if k.isupper()}


def fingerprint(scored: list[Scored]) -> str:
    """sha256 over each scored city-day's slug, run, entry, prices with their times, forecast high and winner."""
    lines = []
    for s in scored:
        d = s.day
        winner = next((b.label for b in d.cd.buckets if b.won), None)
        lines.append("|".join([d.cd.slug, f"{d.run:%Y-%m-%dT%H}", str(int(d.entry.timestamp())),
                               json.dumps(d.mids), json.dumps(d.price_ts), repr(d.high_c), str(winner), d.engine]))
    return hashlib.sha256("\n".join(sorted(lines)).encode()).hexdigest()


def stamp(scored: list[Scored], engine: str, repo: Path = REPO) -> list[str]:
    return [
        f"- Code: {git_state(repo)}",
        f"- Forecast engine: {engine}",
        f"- Rule constants: {json.dumps(rule_constants())}",
        f"- Sample fingerprint (scored city-days, runs, prices, outcomes): {fingerprint(scored)[:16]} "
        f"({len(scored):,} days)",
    ]

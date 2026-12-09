"""`pmscan datacheck`: a data-quality report on the cache, with no results in it.

Offline only: it reads data/cache and never opens a network connection. It doesn't fit the model or apply the
rule, so it can be read before the backtest is unsealed. It checks the things a verdict would silently depend on:
coverage, why city-days drop out, days the old early-close filter removed, how old entry prices are, how markets
resolve, which station each series used, which forecast run was used, and price files with holes.
"""

from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

import numpy as np

from pmscan.rawio import read_json
from pmscan.weather.backtest import Day, _day_end, assemble, coverage_by_month
from pmscan.weather.events import REQUESTED, clean, event_series, resolution_source, station_table
from pmscan.weather.forecasts import candidate_runs
from pmscan.weather.prices import _path as price_path
from pmscan.weather.rule import MIN_PAST_DAYS, MIN_PRICE, SUM_MAX, SUM_MIN, sum_ok
from pmscan.weather.stations import Station

AGE_LIMITS_H = (1, 3, 6)


def cached_events(cache: Path, series: list[str]) -> tuple[list[dict], list[str]]:
    """Closed events from the cache, tagged with the series they were saved under; and series with no file."""
    raws, missing = [], []
    for slug in series:
        path = cache / "events" / "closed" / f"{slug}.json"
        if not path.exists():
            missing.append(slug)
            continue
        raws += [{**e, REQUESTED: slug} for e in read_json(path)]
    return raws, missing


def cached_stations(cache: Path) -> dict[str, Station]:
    path = cache / "stations.json"
    info = read_json(path) if path.exists() else {}
    return {c: Station(c, **v) for c, v in info.items() if v}


def _position(cd) -> str:
    i = next(i for i, b in enumerate(cd.buckets) if b.won)
    return "lowest" if i == 0 else "top" if i == len(cd.buckets) - 1 else "middle"


def early_closes(city_days, stations) -> dict[str, Counter]:
    """Winning bucket position for days the old "closed before day ended" filter dropped, and for all days."""
    out = {"old filter dropped": Counter(), "all city-days with a station": Counter()}
    for cd in city_days:
        st = stations.get(cd.station or "")
        if st is None or cd.resolved_at is None:
            continue
        pos = _position(cd)
        out["all city-days with a station"][pos] += 1
        if cd.resolved_at < _day_end(cd, st.tz):
            out["old filter dropped"][pos] += 1
    return out


def unpriced_by_winner(days: list[Day]) -> dict[str, Counter]:
    """Winning bucket position for days with a price file where some bucket has no point at or before entry (the
    backtest skips them as "no price at entry"), and for every day with a price file."""
    out = {"no price at entry": Counter(), "all days with a price file": Counter()}
    for d in days:
        if d.mids is None:
            continue
        pos = _position(d.cd)
        out["all days with a price file"][pos] += 1
        if None in d.mids:
            out["no price at entry"][pos] += 1
    return out


def _position_rows(counts: dict[str, Counter]) -> list[str]:
    lines = ["| | lowest won | middle won | top won | days |", "|---|---|---|---|---|"]
    for name, c in counts.items():
        total = sum(c.values())
        lines.append(f"| {name} | {c['lowest']:,} ({_pct(c['lowest'], total)}) | {c['middle']:,} ({_pct(c['middle'], total)}) "
                     f"| {c['top']:,} ({_pct(c['top'], total)}) | {total:,} |")
    return lines


def price_ages(days: list[Day]) -> dict[str, list[float]]:
    """Age in hours of each bucket's entry price, for buckets priced at 5c or more and for every priced bucket."""
    out = {"mid 5c or more": [], "every priced bucket": []}
    for d in days:
        if d.mids is None or d.price_ts is None:
            continue
        entry_ts = d.entry.timestamp()
        for m, t in zip(d.mids, d.price_ts):
            if m is None or t is None:
                continue
            age = (entry_ts - t) / 3600
            out["every priced bucket"].append(age)
            if m >= MIN_PRICE:
                out["mid 5c or more"].append(age)
    return out


def runs_used(days: list[Day]) -> Counter:
    names = {0: "primary", 1: "-6h fallback", 2: "-12h fallback"}
    return Counter(names.get(int((candidate_runs(d.entry)[0] - d.run) / timedelta(hours=6)), "other") for d in days)


def price_file_holes(cache: Path, city_days) -> Counter:
    """Price files on disk where some bucket has no history at all (cached for good, never refetched)."""
    out = Counter()
    for cd in city_days:
        path = price_path(cache, cd)
        if not path.exists():
            continue
        history = read_json(path).get("history") or {}
        empty = sum(1 for b in cd.buckets if not history.get(b.yes_token))
        out["files"] += 1
        if empty:
            out["files with a bucket that has no history"] += 1
            out["buckets with no history"] += empty
    return out


def warm_up(days: list[Day]) -> int:
    groups = defaultdict(list)
    for d in days:
        groups[(d.cd.series, d.station.code)].append(d)
    n = 0
    for group in groups.values():
        resolved = sorted(p.cd.resolved_at for p in group if p.cd.resolved_at is not None)
        for d in group:
            n += sum(1 for r in resolved if r < d.entry) < MIN_PAST_DAYS
    return n


def sources_by_series(raws: list[dict], start: date) -> tuple[dict, Counter, set]:
    """Per series: {source: [months]}; totals per (source, month); series whose source changed."""
    per_series: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    totals: Counter = Counter()
    for raw in raws:
        day = raw.get("eventDate")
        if not day or day < start.isoformat():
            continue
        src, month = resolution_source(raw), day[:7]
        per_series[event_series(raw) or "?"][src].append(month)
        totals[(src, month)] += 1
    switched = {s for s, by_src in per_series.items() if len(by_src) > 1}
    return per_series, totals, switched


def _pct(n: int, total: int) -> str:
    return f"{n / total:.0%}" if total else "n/a"


def report(cfg: dict) -> str | None:
    """The report as markdown, or None if there's no cache."""
    w = cfg["weather"]
    cache, start = Path(w["cache_dir"]), date.fromisoformat(w["start_date"])
    if not cache.exists():
        return None
    raws, no_file = cached_events(cache, w["series"])
    city_days, clean_skips = clean(raws, start, closed=True)
    stations = cached_stations(cache)
    days, assemble_skips = assemble(city_days, stations, cache)
    priced = [d for d in days if d.mids is not None and None not in d.mids]
    mids_sum_off = sum(1 for d in priced if not sum_ok(d.mids))

    lines = [
        "# Weather data check",
        "",
        "Data quality only. Nothing here applies the rule, fits the model or looks at how picks did.",
        "",
        "## Coverage by target month",
        "",
        "| month | city-days | forecast ok | prices ok |",
        "|---|---|---|---|",
        *[f"| {r['month']} | {r['city_days']:,} | {r['forecast_ok']:,} | {r['prices_ok']:,} |"
          for r in coverage_by_month(city_days, days)],
        "",
        f"Not downloaded: forecast runs {assemble_skips['forecast not downloaded']:,}, "
        f"price files {sum(1 for d in days if d.mids is None):,}. "
        f"Series with no events file: {', '.join(no_file) if no_file else 'none'}.",
        "",
        "## Funnel",
        "",
        "| step | count |",
        "|---|---|",
        f"| raw events in the cache | {len(raws):,} |",
        *[f"| {k} | {n:,} |" for k, n in sorted(clean_skips.items())],
        f"| city-days | {len(city_days):,} |",
        *[f"| {k} | {n:,} |" for k, n in sorted(assemble_skips.items())],
        f"| with a forecast high | {len(days):,} |",
        f"| of those, warm-up (fewer than {MIN_PAST_DAYS} resolved days before entry) | {warm_up(days):,} |",
        f"| of those, every bucket priced at entry | {len(priced):,} |",
        f"| of the priced, mids summing outside {SUM_MIN:.2f}-{SUM_MAX:.2f} | {mids_sum_off:,} |",
        "",
    ]

    ec = early_closes(city_days, stations)
    lines += [
        "## Early closes (F2)",
        "",
        "Which bucket won on days the old \"closed before the local day ended\" filter used to drop, next to all days. "
        "If the dropped days are mostly \"top\", that filter was removing warm surprises.",
        "",
        *_position_rows(ec),
    ]
    lines += ["", f"Closed at or before entry (skipped now): {assemble_skips['closed at or before entry']:,}.", ""]

    ages = price_ages(days)
    lines += [
        "## Price age at entry (F3)",
        "",
        "How old the last price point at or before 18:00 was. Old points can be stale quotes.",
        "",
        "| buckets | count | median age | over 1h | over 3h | over 6h |",
        "|---|---|---|---|---|---|",
    ]
    for name, a in ages.items():
        arr = np.array(a)
        if not len(arr):
            lines.append(f"| {name} | 0 | n/a | n/a | n/a | n/a |")
            continue
        over = " | ".join(f"{(arr > h).mean():.1%}" for h in AGE_LIMITS_H)
        lines.append(f"| {name} | {len(arr):,} | {np.median(arr):.1f}h | {over} |")
    lines.append("")

    per_series, totals, switched = sources_by_series(raws, start)
    months = sorted({m for _, m in totals})
    srcs = sorted({s for s, _ in totals})
    lines += [
        "## Resolution source (F7)",
        "",
        "From each event's resolution source URL (description if there is none). nws-cli reports use local standard "
        "time all year, so during DST their day is 01:00-01:00 local, not the midnight-midnight day the forecast uses.",
        "",
        "| source | " + " | ".join(months) + " |",
        "|---|" + "---|" * len(months),
        *[f"| {s} | " + " | ".join(f"{totals[(s, m)]:,}" for m in months) + " |" for s in srcs],
        "",
        f"Series whose source changed: {', '.join(sorted(switched)) if switched else 'none'}.",
        "",
    ]
    for s in sorted(switched):
        parts = [f"{src} {min(ms)} to {max(ms)} ({len(ms)})" for src, ms in sorted(per_series[s].items())]
        lines.append(f"- {s}: " + "; ".join(parts))
    if switched:
        lines.append("")

    mismatched = Counter(r[REQUESTED] for r in raws if r.get("seriesSlug") != r[REQUESTED])
    table = station_table(raws, start)
    lines += [
        "## Stations (F12)",
        "",
        "\"flagged\" counts events whose text doesn't contain the code as an upper-case word, a sign the station "
        "regex grabbed something else.",
        "",
        "| series | station | first | last | events | flagged |",
        "|---|---|---|---|---|---|",
        *[f"| {r['series']} | {r['station'] or 'none'} | {r['first']} | {r['last']} | {r['events']:,} | {r['flagged']:,} |"
          for r in table],
        "",
        "Events whose own seriesSlug differs from the series file they were saved in: "
        + (", ".join(f"{k} {n:,}" for k, n in sorted(mismatched.items())) if mismatched else "none")
        + ". (Their price files are looked up under the series file's name.)",
        "",
    ]

    used = runs_used(days)
    holes = price_file_holes(cache, city_days)
    lines += [
        "## Forecast run used (F4)",
        "",
        "| run | city-days |",
        "|---|---|",
        *[f"| {k} | {used[k]:,} |" for k in ("primary", "-6h fallback", "-12h fallback", "other") if used[k] or k != "other"],
        "",
        "## Price files with holes (F5)",
        "",
        f"{holes['files']:,} price files on disk; {holes['files with a bucket that has no history']:,} have at least one "
        f"bucket with no history at all ({holes['buckets with no history']:,} buckets). These are cached for good and "
        "never refetched.",
        "",
        "Which bucket won on days that have a price file but some bucket without a point at or before entry (holes, "
        "or a bucket whose history starts after entry), next to all days with a price file. The backtest doesn't score "
        "these days (they still count as fit history). If they lean toward one end, the skip isn't random.",
        "",
        *_position_rows(unpriced_by_winner(days)),
        "",
    ]
    return "\n".join(lines) + "\n"


def run(cfg: dict) -> tuple[Path | None, str]:
    """Write data/datacheck.md next to the cache. Returns (path or None, text to print)."""
    text = report(cfg)
    cache = Path(cfg["weather"]["cache_dir"])
    if text is None:
        return None, f"no cache at {cache}; nothing to check."
    path = cache.parent / "datacheck.md"
    path.write_text(text, encoding="utf-8")
    return path, text

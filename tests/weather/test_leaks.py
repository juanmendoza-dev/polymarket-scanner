"""Leak tests that don't trust the code under test.

The world here is built with the test's own clock: entry = 18:00 local the day before, allowed run = entry - 8h
floored to 00/06/12/18Z. Both numbers are literals here on purpose; importing ENTRY_HOUR or RUN_LEAD_HOURS (or
calling entry_time / candidate_runs) would let a wrong value shift the code and the world together.

Markets resolve 5-90 minutes after local midnight, like the real ones (KORD 01:09 local, London 04:24 BST is the
slow end), so the previous day resolves about 6-7.5h after entry. Each day's run file has a +15 °C spike in one
hour that is inside the target's UTC day but outside its local day, so a wrong day window shows up.
"""

import math
import random
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from scipy.special import ndtr

from pmscan.rawio import write_json_atomic
from pmscan.weather.backtest import assemble, place_bets, score_days
from pmscan.weather.events import Bucket, CityDay
from pmscan.weather.stations import Station

UTC = timezone.utc
ENTRY_LOCAL = time(18)  # literal, see module docstring
LEAD = timedelta(hours=8)  # literal
DAYS_PER_CITY = 50
WARM_UP = 30  # the rule's MIN_PAST_DAYS, also written out on purpose
FORBIDDEN_PRICE_OFFSETS = (1, 1800, 3540)  # entry + 1s, + 30 min, + 59 min


def our_entry(target: date, tz: str) -> datetime:
    return datetime.combine(target - timedelta(days=1), ENTRY_LOCAL, tzinfo=ZoneInfo(tz)).astimezone(UTC)


def our_run(entry: datetime) -> datetime:
    latest = entry - LEAD
    return latest.replace(hour=latest.hour // 6 * 6, minute=0, second=0, microsecond=0)


@pytest.mark.parametrize(
    "target, tz, entry, run",
    [
        (date(2026, 7, 15), "America/Chicago", datetime(2026, 7, 14, 23, tzinfo=UTC), datetime(2026, 7, 14, 12, tzinfo=UTC)),
        (date(2026, 11, 20), "America/Chicago", datetime(2026, 11, 20, 0, tzinfo=UTC), datetime(2026, 11, 19, 12, tzinfo=UTC)),
        (date(2026, 7, 15), "Asia/Tokyo", datetime(2026, 7, 14, 9, tzinfo=UTC), datetime(2026, 7, 14, 0, tzinfo=UTC)),
        (date(2026, 7, 15), "Asia/Kolkata", datetime(2026, 7, 14, 12, 30, tzinfo=UTC), datetime(2026, 7, 14, 0, tzinfo=UTC)),
        (date(2026, 7, 15), "Europe/London", datetime(2026, 7, 14, 17, tzinfo=UTC), datetime(2026, 7, 14, 6, tzinfo=UTC)),
    ],
)
def test_the_tests_own_clock(target, tz, entry, run):
    assert our_entry(target, tz) == entry
    assert our_run(entry) == run


@dataclass(frozen=True)
class City:
    series: str
    station: Station
    start: date
    spike_day: int  # spike at this local time on target + spike_day, which must be in the target's UTC day
    spike_time: time


CITIES = [
    City("chi-summer", Station("KCHS", 41.9, -87.9, "America/Chicago"), date(2026, 6, 1), -1, time(23)),
    City("chi-autumn", Station("KCHA", 41.8, -87.7, "America/Chicago"), date(2026, 10, 15), -1, time(23)),
    City("london", Station("EGLL", 51.5, -0.5, "Europe/London"), date(2026, 7, 1), 1, time(0)),
    City("tokyo", Station("RJTT", 35.5, 139.8, "Asia/Tokyo"), date(2026, 6, 1), 1, time(1)),
    City("kolkata", Station("VECC", 22.6, 88.4, "Asia/Kolkata"), date(2026, 6, 1), 1, time(0, 30)),
]
STATIONS = {c.station.code: c.station for c in CITIES}


def _buckets(tag: str, winner_c: float) -> tuple[Bucket, ...]:
    out = [Bucket("9°C or below", -math.inf, 9.5, "C", f"{tag}-lo", None)]
    out += [Bucket(f"{v}°C", v - 0.5, v + 0.5, "C", f"{tag}-{v}", None) for v in range(10, 31)]
    out += [Bucket("31°C or higher", 30.5, math.inf, "C", f"{tag}-hi", None)]
    return tuple(replace(b, won=b.lo <= winner_c < b.hi) for b in out)


def _flip(cd: CityDay) -> CityDay:
    """Same day and tokens, but the top bucket won."""
    last = len(cd.buckets) - 1
    return replace(cd, buckets=tuple(replace(b, won=i == last) for i, b in enumerate(cd.buckets)))


def _path(cache, code, run):
    return cache / "forecasts" / code / f"{run:%Y-%m-%dT%H}.json"


def _cycle(run: datetime, base: float, tz: str, spike: datetime | None) -> dict:
    """96 hourly values from `run`: a daily cycle peaking at base at 15:00 local, plus +15 °C at `spike`."""
    zone, times, temps = ZoneInfo(tz), [], []
    for h in range(96):
        t = run + timedelta(hours=h)
        local = t.astimezone(zone)
        v = base - 6.0 + 6.0 * math.cos(2 * math.pi * (local.hour + local.minute / 60 - 15) / 24)
        times.append(t.strftime("%Y-%m-%dT%H:%M"))
        temps.append(v + 15.0 if t == spike else v)
    return {"time": times, "temperature_2m": temps}


def _local_max(fc: dict, target: date, tz: str) -> float:
    zone = ZoneInfo(tz)
    vals = [v for t, v in zip(fc["time"], fc["temperature_2m"])
            if datetime.fromisoformat(t).replace(tzinfo=UTC).astimezone(zone).date() == target]
    return max(vals)


@dataclass
class World:
    cache: object
    days: list[CityDay]
    city: dict[str, City] = field(default_factory=dict)  # slug -> city
    entry: dict[str, datetime] = field(default_factory=dict)
    run: dict[str, datetime] = field(default_factory=dict)  # the run the day must use
    high: dict[str, float] = field(default_factory=dict)
    mids: dict[str, list[float]] = field(default_factory=dict)
    forbidden_runs: set = field(default_factory=set)  # (code, run) that no day may use

    def write_prices(self, cd: CityDay, later_shifts=(5, 7, 9)):
        ts = int(self.entry[cd.slug].timestamp())
        mids = self.mids[cd.slug]
        last = ts if cd.target.day % 2 else ts - 1800  # the price used sits exactly at entry on odd days
        history = {}
        for i, b in enumerate(cd.buckets):
            pts = [{"t": ts - 3 * 3600, "p": 0.5}, {"t": last, "p": mids[i]}]
            pts += [{"t": ts + off, "p": mids[(i + k) % len(mids)]} for off, k in zip(FORBIDDEN_PRICE_OFFSETS, later_shifts)]
            history[b.yes_token] = pts
        write_json_atomic(self.cache / "prices" / cd.series / f"{cd.target}.json", {"entry_ts": ts, "history": history})


def build(cache, seed=0) -> World:
    rng = random.Random(seed)
    w = World(cache, [])
    used, newer = {}, set()
    for c in CITIES:
        tz = c.station.tz
        for k in range(DAYS_PER_CITY):
            target = c.start + timedelta(days=k)
            entry = our_entry(target, tz)
            allowed = our_run(entry)
            base = round(rng.uniform(14, 24), 1)
            truth = base + 1.0 + rng.gauss(0, 1.0)
            resolved = (datetime.combine(target + timedelta(days=1), time(0), tzinfo=ZoneInfo(tz)).astimezone(UTC)
                        + timedelta(minutes=rng.uniform(5, 90)))
            cd = CityDay(c.series, f"{c.series}-{target}", target, c.station.code,
                         _buckets(f"{c.series}{target}", math.floor(truth + 0.5)), resolved, 0.01)
            spike = datetime.combine(target + timedelta(days=c.spike_day), c.spike_time, tzinfo=ZoneInfo(tz)).astimezone(UTC)
            assert spike.date() == target and spike.astimezone(ZoneInfo(tz)).date() != target  # world sanity

            fallback = 2 if k % 13 == 12 else 1 if k % 9 == 8 else 0  # how many allowed runs are missing at source
            for i in range(fallback):
                used[(c.station.code, allowed - i * timedelta(hours=6))] = {"unavailable": "not available"}
            run = allowed - fallback * timedelta(hours=6)
            fc = _cycle(run, base, tz, spike)
            used[(c.station.code, run)] = fc
            newer |= {(c.station.code, allowed + timedelta(hours=h)) for h in (6, 12)}

            w.days.append(cd)
            w.city[cd.slug], w.entry[cd.slug], w.run[cd.slug] = c, entry, run
            w.high[cd.slug] = _local_max(fc, target, tz)
            w.mids[cd.slug] = [float(ndtr((b.hi - base - 1.0) / 3.0) - ndtr((b.lo - base - 1.0) / 3.0)) for b in cd.buckets]
            w.write_prices(cd)

    w.forbidden_runs = newer - set(used)
    for code, run in w.forbidden_runs:
        write_json_atomic(_path(cache, code, run), _cycle(run, 40.0, STATIONS[code].tz, None))
    for (code, run), body in used.items():
        write_json_atomic(_path(cache, code, run), body)
    return w


@pytest.fixture
def world(tmp_path):
    return build(tmp_path / "cache")


def run_all(w: World, days=None):
    assembled, skips = assemble(w.days if days is None else days, STATIONS, w.cache)
    scored, score_skips = score_days(assembled)
    return assembled, scored, place_bets(scored, 0.02)


def _scored(scored, slug):
    return next(s for s in scored if s.day.cd.slug == slug)


def _group(w: World, series: str, days=None):
    return [cd for cd in (w.days if days is None else days) if cd.series == series]


def test_every_day_uses_what_an_18_00_trader_had(world):
    """Entry time, run, daily high and prices, each compared with the test's own answer."""
    assembled, _, _ = run_all(world)
    assert {d.cd.slug for d in assembled} == {cd.slug for cd in world.days}
    fallbacks = 0
    for d in assembled:
        slug = d.cd.slug
        assert d.entry == world.entry[slug], slug
        assert d.run == world.run[slug], slug
        assert d.high_c == pytest.approx(world.high[slug], abs=1e-9), slug
        assert list(d.mids) == world.mids[slug], slug
        fallbacks += d.run != our_run(world.entry[slug])
    assert fallbacks >= 2 * len(CITIES)  # the -6h and -12h fallback days were really exercised


def test_fit_uses_only_days_resolved_before_entry(world):
    _, scored, _ = run_all(world)
    assert len(scored) >= 15 * len(CITIES)
    for s in scored:
        slug = s.day.cd.slug
        want = sum(1 for cd in _group(world, s.day.cd.series) if cd.resolved_at < world.entry[slug])
        assert s.n_past == want, slug
    # day k has k-1 days resolved before its entry, so the first 31 days of each city are warm-up
    assert len(scored) == (DAYS_PER_CITY - WARM_UP - 1) * len(CITIES)


def _last_bet_per_city(scored, bets):
    out = {}
    for b in bets:
        out[b["series"]] = b
    assert set(out) == {c.series for c in CITIES}
    return out


def test_forbidden_inputs_change_nothing(world):
    _, scored, bets = run_all(world)

    # runs newer than allowed get wild temperatures, prices after entry get other (still summing to ~1) values
    for code, run in world.forbidden_runs:
        write_json_atomic(_path(world.cache, code, run), _cycle(run, -40.0, STATIONS[code].tz, None))
    for cd in world.days:
        world.write_prices(cd, later_shifts=(11, 3, 17))
    _, scored2, bets2 = run_all(world)
    assert [(s.day.cd.slug, s.probs, s.bias, s.sigma) for s in scored2] == [
        (s.day.cd.slug, s.probs, s.bias, s.sigma) for s in scored]
    assert bets2 == bets

    # every day resolved at or after X's entry gets a different winner, X itself included. The pick must not move;
    # only X's own settlement (won, profit) may.
    def pick(b):
        return {k: v for k, v in b.items() if k not in ("won", "profit")}

    for series, x in _last_bet_per_city(scored, bets).items():
        group = _group(world, series)
        flipped = [_flip(cd) if cd.resolved_at >= x["entry"] else cd for cd in group]
        assert flipped != group
        _, scored3, bets3 = run_all(world, flipped)
        assert _scored(scored3, x["slug"]).probs == _scored(scored, x["slug"]).probs, series
        assert pick(next(b for b in bets3 if b["slug"] == x["slug"])) == pick(x), series


@pytest.mark.parametrize("city", [c.series for c in CITIES])
def test_boundary_days_one_minute_either_side_of_entry(world, city):
    """Y resolves one minute before X's entry and must count; Z one minute after and must not; W exactly at entry,
    to the second, must not either (the outcome wasn't out yet when the trader decided). All three are late
    resolutions of earlier days (X-3, X-2, X-4), so their own day had ended and no early-close rule can drop them."""
    group = _group(world, city)
    x = group[-5]
    entry = world.entry[x.slug]
    y, z, w = group[-8], group[-7], group[-9]
    timed = [replace(cd, resolved_at=entry - timedelta(minutes=1)) if cd is y
             else replace(cd, resolved_at=entry + timedelta(minutes=1)) if cd is z
             else replace(cd, resolved_at=entry) if cd is w else cd for cd in group]
    _, base, _ = run_all(world, timed)
    probs = _scored(base, x.slug).probs
    assert _scored(base, x.slug).n_past == sum(1 for cd in timed if cd.resolved_at < entry)

    flip_y = [_flip(cd) if cd.slug == y.slug else cd for cd in timed]
    _, got, _ = run_all(world, flip_y)
    assert _scored(got, x.slug).probs != probs  # positive control: a day resolved before entry does count

    flip_z = [_flip(cd) if cd.slug == z.slug else cd for cd in timed]
    _, got, _ = run_all(world, flip_z)
    assert _scored(got, x.slug).probs == probs

    flip_w = [_flip(cd) if cd.slug == w.slug else cd for cd in timed]
    _, got, _ = run_all(world, flip_w)
    assert _scored(got, x.slug).probs == probs


@pytest.mark.parametrize("city", [c.series for c in CITIES])
def test_day_that_closed_early_still_counts(world, city):
    """E closed at 15:00 local on its own target day because the top bucket won (a warm surprise: "31°C or higher"
    was already reached). It was open at its own entry, 18:00 the day before, so it is still a test day. Its outcome
    was public 3h before the next day's entry, so it counts in that day's fit, and which bucket won matters there.
    A filter that drops days closing before their local day ends keys on the outcome; this catches one."""
    c = next(c for c in CITIES if c.series == city)
    group = _group(world, city)
    e, nxt = group[-3], group[-2]
    assert not e.buckets[-1].won  # so _flip really changes the winner
    closed = datetime.combine(e.target, time(15), tzinfo=ZoneInfo(c.station.tz)).astimezone(UTC)
    assert world.entry[e.slug] < closed < world.entry[nxt.slug]  # by the test's own clock

    _, plain, _ = run_all(world, group)
    early = [replace(_flip(cd), resolved_at=closed) if cd is e else cd for cd in group]
    _, got, _ = run_all(world, early)
    assert e.slug in {s.day.cd.slug for s in got}
    assert _scored(got, nxt.slug).n_past == _scored(plain, nxt.slug).n_past + 1
    assert _scored(got, nxt.slug).n_past == sum(1 for cd in early if cd.resolved_at < world.entry[nxt.slug])

    same_time_old_winner = [replace(cd, resolved_at=closed) if cd is e else cd for cd in group]
    _, other, _ = run_all(world, same_time_old_winner)
    assert _scored(other, nxt.slug).n_past == _scored(got, nxt.slug).n_past
    assert _scored(other, nxt.slug).probs != _scored(got, nxt.slug).probs


def test_fallback_skips_to_older_runs_never_newer(world):
    """Allowed run unavailable at source, the 6h-older one has data, and a newer forbidden run has data too."""
    c = CITIES[0]
    cd = _group(world, c.series)[8]  # k % 9 == 8: the allowed run is cached as unavailable
    allowed = our_run(world.entry[cd.slug])
    assert world.run[cd.slug] == allowed - timedelta(hours=6)
    assert (c.station.code, allowed + timedelta(hours=6)) in world.forbidden_runs
    assembled, _ = assemble([cd], STATIONS, world.cache)
    assert assembled[0].run == allowed - timedelta(hours=6)
    assert assembled[0].high_c == pytest.approx(world.high[cd.slug], abs=1e-9)

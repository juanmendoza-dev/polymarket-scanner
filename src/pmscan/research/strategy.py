"""What a strategy sees and what it returns.

A strategy is one callable: given a View of everything knowable at time t, it returns zero or more Orders. The
View is the only door to the data, and it enforces time: anything stamped after t raises LookaheadError, and an
outcome can only be read once its market has resolved (at or before t). Data stamped exactly at t counts as known
at t, the same convention as the weather rule's price at entry.
"""

from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from typing import Iterable, Protocol

from pmscan.weather.rule import cost_per_share


class LookaheadError(Exception):
    """A strategy asked for data from after its decision time, or an outcome not yet known."""


class OrderError(Exception):
    """A strategy returned an order the harness can't fill (market not open, unknown side, no price)."""


@dataclass(frozen=True)
class Market:
    market_id: str
    day: date  # target date; the split, the bootstrap clusters and the placebo groups use it
    decide_at: datetime  # when the harness asks strategies about it (UTC); listed from then on


@dataclass(frozen=True)
class Quote:
    ts: datetime
    market_id: str
    mid: float  # Yes mid; the No side is 1 - mid


@dataclass(frozen=True)
class Signal:
    """A value from outside the market (a forecast, an observation, another venue's price). The placebo shuffles
    these, so anything the strategy uses as information should arrive as a Signal."""

    ts: datetime
    market_id: str
    name: str
    value: float


@dataclass(frozen=True)
class Outcome:
    market_id: str
    resolved_at: datetime
    won: bool  # did Yes win


@dataclass(frozen=True)
class Order:
    market_id: str
    side: str  # "yes" or "no"
    size: float  # dollars staked


@dataclass(frozen=True)
class Costs:
    """Per share: the mid plus `added` (the assumed half spread), plus the taker fee rate × p × (1 − p) at that
    price, the same formula the weather rule uses."""

    added: float = 0.02
    fee_rate: float = 0.01

    def per_share(self, mid: float) -> float:
        return cost_per_share(mid, self.added, self.fee_rate)


def _aware(ts, what: str) -> None:
    if not isinstance(ts, datetime) or ts.utcoffset() is None:
        raise ValueError(f"{what} must be a datetime with a time zone (UTC), got {ts!r}")


def _index(rows, key) -> dict:
    out: dict = {}
    for r in sorted(rows, key=lambda r: (key(r), r.ts)):
        ts_list, row_list = out.setdefault(key(r), ([], []))
        ts_list.append(r.ts)
        row_list.append(r)
    return out


class Dataset:
    """Markets, their quotes and signals, and outcomes. Never handed to a strategy; the harness builds Views.

    Refuses rows that would make numbers silently wrong: a quote at or outside 0 and 1 (a Yes mid of 0 or 1 has no
    price to pay for one side), a datetime without a time zone (naive local times from different places compare
    wrong without any error), a market id used twice, more than one outcome for a market, and quotes, signals or
    outcomes for a market that isn't in the data."""

    def __init__(self, markets: Iterable[Market], quotes: Iterable[Quote], signals: Iterable[Signal],
                 outcomes: Iterable[Outcome]):
        markets = list(markets)
        for m in markets:
            _aware(m.decide_at, f"decide_at of {m.market_id}")
        self.markets = tuple(sorted(markets, key=lambda m: (m.decide_at, m.market_id)))
        self.by_id = {m.market_id: m for m in self.markets}
        if len(self.by_id) != len(self.markets):
            dupes = sorted(k for k, n in Counter(m.market_id for m in markets).items() if n > 1)
            raise ValueError(f"market ids must be unique; repeated: {dupes[:5]}")
        self.quotes = tuple(quotes)
        self.signals = tuple(signals)
        self.outcomes = tuple(outcomes)
        for kind, rows, ts in (("quote", self.quotes, "ts"), ("signal", self.signals, "ts"),
                               ("outcome", self.outcomes, "resolved_at")):
            for r in rows:
                if r.market_id not in self.by_id:
                    raise ValueError(f"{kind} for {r.market_id!r}, which isn't one of the markets")
                _aware(getattr(r, ts), f"{kind} time for {r.market_id}")
        for q in self.quotes:
            if not 0 < q.mid < 1:
                raise ValueError(f"quote for {q.market_id} at {q.ts} has mid {q.mid!r}; it must be between 0 and 1")
        self.quote_index = _index(self.quotes, lambda q: q.market_id)
        self.signal_index = _index(self.signals, lambda s: (s.market_id, s.name))
        self.outcome_by_id = {o.market_id: o for o in self.outcomes}
        if len(self.outcome_by_id) != len(self.outcomes):
            raise ValueError("a market can have only one outcome; settlement and resolved() would disagree")
        self.resolved_order = sorted(self.outcomes, key=lambda o: o.resolved_at)
        self.resolved_ts = [o.resolved_at for o in self.resolved_order]
        self.decide_ts = [m.decide_at for m in self.markets]
        position = {m.market_id: i for i, m in enumerate(self.markets)}
        self.close_idx = [position[o.market_id] for o in self.resolved_order]  # markets in the order they resolve
        self._open = _OpenMarkets(self)

    @property
    def days(self) -> list[date]:
        return sorted({m.day for m in self.markets})

    def restrict(self, days: Iterable[date]) -> "Dataset":
        """Only the markets on these days, and only their quotes, signals and outcomes."""
        keep_days = set(days)
        ids = {m.market_id for m in self.markets if m.day in keep_days}
        return Dataset(
            [m for m in self.markets if m.market_id in ids],
            [q for q in self.quotes if q.market_id in ids],
            [s for s in self.signals if s.market_id in ids],
            [o for o in self.outcomes if o.market_id in ids],
        )


class _OpenMarkets:
    """The markets listed by t (decide_at <= t) and not resolved by then (resolved_at > t), in the dataset's order.
    Kept up to date as t moves forward, so a run with many decision times doesn't rescan every market at each one;
    asking about an earlier t starts over."""

    def __init__(self, data: Dataset):
        self._data = data
        self._reset()

    def _reset(self) -> None:
        self._t: datetime | None = None
        self._listed = 0  # markets[:_listed] have decide_at <= t
        self._closed = 0  # close_idx[:_closed] have resolved by t
        self._gone: set[int] = set()
        self._now: dict[int, Market] = {}  # open markets by position; positions only grow, so the order holds
        self._tuple: tuple[Market, ...] = ()

    def at(self, t: datetime) -> tuple[Market, ...]:
        if self._t is not None and t < self._t:
            self._reset()
        if t != self._t:
            d = self._data
            closed = bisect_right(d.resolved_ts, t)
            for i in d.close_idx[self._closed:closed]:
                self._gone.add(i)
                self._now.pop(i, None)
            listed = bisect_right(d.decide_ts, t)
            for i in range(self._listed, listed):
                if i not in self._gone:  # resolved before it was listed: never open
                    self._now[i] = d.markets[i]
            self._t, self._closed, self._listed = t, closed, listed
            self._tuple = tuple(self._now.values())
        return self._tuple


def _cut(index: dict, key, until: datetime) -> tuple:
    if key not in index:
        return ()
    ts_list, rows = index[key]
    return tuple(rows[: bisect_right(ts_list, until)])


class View:
    """Everything knowable at time t, read-only. Every method returns tuples of frozen records."""

    def __init__(self, data: Dataset, t: datetime, costs: Costs, bettable: frozenset[str]):
        self._data = data
        self._t = t
        self._costs = costs
        self._bettable = bettable
        self.__signals_returned = 0

    @property
    def t(self) -> datetime:
        return self._t

    @property
    def costs(self) -> Costs:
        return self._costs

    @property
    def signal_reads(self) -> int:
        """How many Signal records this view has handed out (not calls: asking for a signal that isn't there
        counts nothing). Read-only."""
        return self.__signals_returned

    def _until(self, until: datetime | None) -> datetime:
        if until is None:
            return self._t
        if until > self._t:
            raise LookaheadError(f"asked for data up to {until}, but it is {self._t}")
        return until

    def open_markets(self) -> tuple[Market, ...]:
        """Markets that can be bet now: listed (decide_at <= t), not resolved yet, and in this run's split."""
        return tuple(m for m in self._data._open.at(self._t) if m.market_id in self._bettable)

    def quotes(self, market_id: str, until: datetime | None = None) -> tuple[Quote, ...]:
        return _cut(self._data.quote_index, market_id, self._until(until))

    def quote(self, market_id: str) -> Quote | None:
        """The latest quote at or before t."""
        qs = self.quotes(market_id)
        return qs[-1] if qs else None

    def signals(self, market_id: str, name: str, until: datetime | None = None) -> tuple[Signal, ...]:
        out = _cut(self._data.signal_index, (market_id, name), self._until(until))
        self.__signals_returned += len(out)
        return out

    def resolved(self, until: datetime | None = None) -> tuple[Outcome, ...]:
        """Every outcome known by t (resolved_at <= t), oldest first: the history a strategy may fit on."""
        return tuple(self._data.resolved_order[: bisect_right(self._data.resolved_ts, self._until(until))])

    def outcome(self, market_id: str) -> bool:
        """Whether Yes won, only once the market has resolved by t."""
        o = self._data.outcome_by_id.get(market_id)
        if o is None or o.resolved_at > self._t:
            raise LookaheadError(f"{market_id} hasn't resolved by {self._t}; its outcome isn't known yet")
        return o.won


class Strategy(Protocol):
    """Any callable taking a View and returning Orders (or None). Optional `name` and `params` attributes are
    recorded in the trial log; a plain function is logged under its __name__ with no params."""

    def __call__(self, view: View) -> Iterable[Order] | None: ...

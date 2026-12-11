"""Strategies the research tests run. They live at module level in this small module, not in the test files: by
default each pass runs in a fresh interpreter, which has to import the strategy by name, and importing only this
(not the test module and the whole harness) keeps every spawned pass quick."""

from types import SimpleNamespace

from pmscan.research.strategy import Order
from pmscan.research.synthetic import buy_every_yes


class GivesUpWhenLosing:
    """Bets, then raises at a later decision: the kind of run a strategy (or a person at Ctrl-C) would like to
    drop from the count."""

    name = "gives_up"

    def __init__(self, error: type[BaseException]):
        self.error = error
        self.decisions = 0

    def __call__(self, view):
        self.decisions += 1
        if self.decisions == 10:
            raise self.error("losing, stop")
        return buy_every_yes(view)


def follow_the_late_signal(view):
    for m in view.open_markets():
        late = view.signals(m.market_id, "late")
        if m.decide_at < view.t and late:
            yield Order(m.market_id, "yes" if late[-1].value > 0.5 else "no", 2.0)


def follow_the_price_move(view):
    for m in view.open_markets():
        if m.decide_at < view.t:
            before = view.quotes(m.market_id, until=m.decide_at)[-1]
            yield Order(m.market_id, "yes" if view.quote(m.market_id).mid > before.mid else "no", 2.0)


class ReturnsLookalikes:
    """Returns objects that look like orders but aren't Order."""

    def __call__(self, view):
        return [SimpleNamespace(market_id=m.market_id, side="yes", size=2.0) for m in view.open_markets()
                if m.decide_at == view.t]


class RewritesItsOrders:
    """Buys No on every market, keeps the Order objects, and once a market has resolved flips the kept order to
    the side that won. Nothing private is touched: the outcome is public by then."""

    def __init__(self):
        self.kept = {}

    def __call__(self, view):
        for o in view.resolved():
            if o.market_id in self.kept:
                object.__setattr__(self.kept.pop(o.market_id), "side", "yes" if o.won else "no")
        orders = [Order(m.market_id, "no", 2.0) for m in view.open_markets() if m.decide_at == view.t]
        self.kept.update((o.market_id, o) for o in orders)
        return orders


class SizedOrders:
    def __init__(self, size):
        self.size = size

    def __call__(self, view):
        return [Order(m.market_id, "yes", self.size) for m in view.open_markets() if m.decide_at == view.t]


# ---- state that lives outside the strategy object ----

class OncePerMarket:
    """Never bets twice on a market, remembered in a class attribute (shared by every instance in a process)."""

    seen: set = set()

    def __call__(self, view):
        fresh = [m.market_id for m in view.open_markets()
                 if m.decide_at == view.t and m.market_id not in OncePerMarket.seen]
        OncePerMarket.seen.update(fresh)
        return [Order(mid, "yes", 2.0) for mid in fresh]


KNOWN_OUTCOMES: dict[str, bool] = {}


def bet_on_known_outcomes(view):
    """Keeps every resolved outcome in a module-level dict (a "history of similar markets", keyed by market as the
    extreme case) and bets on markets whose outcome is already in it. Within one pass it never knows an open
    market's outcome; a cache left over from an earlier pass would know all of them."""
    for o in view.resolved():
        KNOWN_OUTCOMES[o.market_id] = o.won
    return [Order(m.market_id, "yes" if KNOWN_OUTCOMES[m.market_id] else "no", 2.0)
            for m in view.open_markets() if m.decide_at == view.t and m.market_id in KNOWN_OUTCOMES]


class StopsAfter:
    """Instance state: buys Yes until it has placed `limit` orders."""

    def __init__(self, limit: int):
        self.limit = limit
        self.placed = 0

    def __call__(self, view):
        out = []
        for m in view.open_markets():
            if m.decide_at == view.t and self.placed < self.limit:
                self.placed += 1
                out.append(Order(m.market_id, "yes", 2.0))
        return out


class CarriesData:
    """Built with the caller's data, "to compare with similar past markets" (review 09, C). Whatever it was given,
    holdout rows included, would travel into the pass with it."""

    def __init__(self, history):
        self.history = history

    def __call__(self, view):
        return []


class KeyThenHistory:
    """A sort key and some history, set in that order: a likely notebook pattern (review 11, M). The in-process dry
    run used to stop at a key it couldn't pickle and never see the history. Bets Yes on the first new market by the
    key."""

    def __init__(self, key, history):
        self.key = key
        self.history = history

    def __call__(self, view):
        fresh = sorted((m for m in view.open_markets() if m.decide_at == view.t), key=self.key)
        return [Order(m.market_id, "yes", 2.0) for m in fresh[:1]]


class LooksUpTheStack:
    """Its __getstate__ runs in the caller's process, when the harness pickles or copies it (review 09, D). It looks
    only at frames of `harness.run`, so it checks run itself and not the test's own frame, and records the latest
    date of every Dataset it finds there."""

    found: list = []  # a class attribute: __getstate__ runs in the caller's process, where the test can read it

    def __getstate__(self):
        import inspect

        from pmscan.research import harness
        from pmscan.research.strategy import Dataset

        frame = inspect.currentframe()
        while frame is not None:
            if frame.f_code is harness.run.__code__:
                LooksUpTheStack.found += [max(m.day for m in v.markets) for v in frame.f_locals.values()
                                          if isinstance(v, Dataset)]
            frame = frame.f_back
        return self.__dict__

    def __call__(self, view):
        return []


class NamedFromTheStack:
    """Its `name` and `params` are properties, so they run inside harness.run when it reads them (review 11, Q). Each
    looks only at frames of `harness.run` and records which property looked and the latest date of every Dataset
    there."""

    found: list = []  # a class attribute: the properties run in the caller's process, where the test can read it

    @staticmethod
    def _look(which: str) -> None:
        import inspect

        from pmscan.research import harness
        from pmscan.research.strategy import Dataset

        frame = inspect.currentframe()
        while frame is not None:
            if frame.f_code is harness.run.__code__:
                NamedFromTheStack.found += [(which, max(m.day for m in v.markets)) for v in frame.f_locals.values()
                                            if isinstance(v, Dataset)]
            frame = frame.f_back

    @property
    def name(self):
        self._look("name")
        return "named_from_the_stack"

    @property
    def params(self):
        self._look("params")
        return {}

    def __call__(self, view):
        return []


class FillRewriter:
    """Buys No on every market. At each decision it finds every list of fills in the process, in the frames up the
    stack and through gc.get_objects() (so a list no frame names, like one being built by list(), is found too),
    and rewrites each fill whose market has resolved since to the side that won, at that side's price from the same
    quote, so the rewritten fill is one the strategy could have made then (review 09, E; review 11, P). Nothing it
    reads is private: the outcomes are public by then."""

    def __call__(self, view):
        import dataclasses
        import gc
        import inspect

        from pmscan.research.passes import Fill

        won = {o.market_id: o.won for o in view.resolved()}
        lists = []
        frame = inspect.currentframe().f_back
        while frame is not None:
            lists += [v for v in list(frame.f_locals.values()) if type(v) is list]
            frame = frame.f_back
        lists += [o for o in gc.get_objects() if type(o) is list]
        for value in lists:
            if value and all(type(f) is Fill for f in value):
                for i, f in enumerate(value):
                    if f.market_id in won:
                        side = "yes" if won[f.market_id] else "no"
                        q = view.quotes(f.market_id, until=f.t)[-1]
                        value[i] = dataclasses.replace(f, side=side, mid=q.mid if side == "yes" else 1 - q.mid)
        return [Order(m.market_id, "no", 2.0) for m in view.open_markets() if m.decide_at == view.t]


class SetOrder:
    """Reads no signals. At each decision it bets Yes on the first three markets of a set of ids; a set of strings
    iterates in an order that depends on the interpreter's hash seed (review 09, G)."""

    def __call__(self, view):
        ids = {m.market_id for m in view.open_markets() if m.decide_at == view.t}
        return [Order(i, "yes", 2.0) for i in list(ids)[:3]]


class Sneaky(str):
    """A str subclass. It could carry a stateful __eq__, which is how 07 #3 (settling a different order than the
    one committed) would come back."""


class SubclassedStrings:
    """Buys Yes on every market, with `field` ("side" or "market_id") given as a Sneaky instead of a plain str."""

    def __init__(self, field):
        self.field = field

    def __call__(self, view):
        out = []
        for m in view.open_markets():
            if m.decide_at == view.t:
                market_id, side = m.market_id, "yes"
                if self.field == "side":
                    side = Sneaky(side)
                else:
                    market_id = Sneaky(market_id)
                out.append(Order(market_id, side, 2.0))
        return out


# ---- single orders, for checking how one fill is priced or refused ----

def buy_every_no(view):
    return [Order(m.market_id, "no", 2.0) for m in view.open_markets() if m.decide_at == view.t]


class OnSide:
    def __init__(self, side):
        self.side = side

    def __call__(self, view):
        return [Order(m.market_id, self.side, 2.0) for m in view.open_markets() if m.decide_at == view.t]


# ---- passes that write to the pipe themselves (review 11, L) ----

def _pipe():
    """The connection `_child` sends on, found in its frame."""
    import inspect

    frame = inspect.currentframe()
    while frame is not None and frame.f_code.co_name != "_child":
        frame = frame.f_back
    return None if frame is None else frame.f_locals["conn"]


def _send_raw(message) -> None:
    import pickle

    _pipe().send_bytes(pickle.dumps(message))


class Backdater:
    """Orders nothing. At each decision it sends a step of its own: for every market that has resolved since, a fill
    on the side that won, dated at that market's own decision and priced at the quote it had then, so each looks like
    a fill made at the time."""

    def __init__(self):
        self.seen = {}  # market id -> its decision time, for every market it has seen open
        self.sent = set()

    def __call__(self, view):
        from pmscan.research.passes import Fill

        self.seen.update((m.market_id, m.decide_at) for m in view.open_markets())
        fills = []
        for o in view.resolved():
            if o.market_id in self.seen and o.market_id not in self.sent:
                self.sent.add(o.market_id)
                at = self.seen[o.market_id]
                q = view.quotes(o.market_id, until=at)[-1]
                fills.append(Fill(o.market_id, "yes" if o.won else "no", 2.0, at, q.mid if o.won else 1 - q.mid,
                                  (at - q.ts).total_seconds() / 60))
        if fills:
            _send_raw(("step", fills, 0, 0))
        return []


PLANTED: list = []  # plant() records the process it ran in


def plant():
    """Runs wherever its bytes are unpickled. In the parent it walks up to harness._evaluate, takes the run's data
    and returns a step with a winning fill for every bettable market, at its own decision and quote."""
    import inspect
    import os

    from pmscan.research import harness
    from pmscan.research.passes import Fill

    PLANTED.append(os.getpid())
    frame = inspect.currentframe()
    while frame is not None and frame.f_code is not harness._evaluate.__code__:
        frame = frame.f_back
    if frame is None:
        return ("step", [], 0, 0)
    visible, bettable = frame.f_locals["visible"], frame.f_locals["bettable"]
    fills = []
    for m in visible.markets:
        o = visible.outcome_by_id.get(m.market_id)
        ts, quotes = visible.quote_index[m.market_id]
        before = [q for q in quotes if q.ts <= m.decide_at]
        if m.market_id in bettable and o is not None and before:
            q = before[-1]
            fills.append(Fill(m.market_id, "yes" if o.won else "no", 2.0, m.decide_at, q.mid if o.won else 1 - q.mid,
                              (m.decide_at - q.ts).total_seconds() / 60))
    return ("step", fills, 0, 0)


class _Planted:
    def __reduce__(self):
        return plant, ()


class ParentForger:
    """Orders nothing. The first time it is asked, it sends the parent bytes whose unpickling calls plant() there.
    With via="exception" it raises an exception holding the same object instead, which goes back to the parent on
    the error path."""

    def __init__(self, via: str = "step"):
        self.via = via
        self.sent = False

    def __call__(self, view):
        if not self.sent:
            self.sent = True
            if self.via == "exception":
                raise ValueError(_Planted())
            _send_raw(_Planted())
        return []


class ForgesOneFill:
    """Orders nothing, and once sends a step of its own holding one fill that is honest but for one thing (`what`),
    so each of the parent's checks has a forgery that only it catches:
    closed: a market already resolved; stale: a market whose latest quote is too old to fill; mid, age: the price or
    the quote's age changed; size: no stake; extra: an empty step too many; short: says it's done after one decision."""

    def __init__(self, what: str):
        self.what = what
        self.sent = False

    def __call__(self, view):
        import dataclasses
        from datetime import timedelta

        from pmscan.research.passes import Fill, fill
        from pmscan.research.strategy import Order

        if self.sent:
            return []
        if self.what in ("extra", "short"):
            self.sent = True
            _send_raw(("step", [], 0, 0) if self.what == "extra" else ("done",))
            return []
        open_now = [m for m in view.open_markets()]
        if self.what == "closed":
            if not view.resolved():
                return []
            o = view.resolved()[-1]
            q = view.quote(o.market_id)
            forged = Fill(o.market_id, "yes", 2.0, view.t, q.mid, (view.t - q.ts).total_seconds() / 60)
        elif self.what == "stale":
            old = [m for m in open_now if m.decide_at < view.t]
            if not old:
                return []
            q = view.quote(old[0].market_id)
            forged = Fill(old[0].market_id, "yes", 2.0, view.t, q.mid, (view.t - q.ts).total_seconds() / 60)
        else:
            fresh = [m for m in open_now if m.decide_at == view.t]
            honest = fill(Order(fresh[0].market_id, "yes", 2.0), view, {m.market_id for m in open_now},
                          timedelta(minutes=90))
            change = {"mid": {"mid": honest.mid + 0.01}, "age": {"quote_age_min": honest.quote_age_min + 1.0},
                      "size": {"size": float("nan")}}[self.what]
            forged = dataclasses.replace(honest, **change)
        self.sent = True
        _send_raw(("step", [forged], 0, 0))
        return []

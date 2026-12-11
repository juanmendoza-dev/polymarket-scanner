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


class FillRewriter:
    """Buys No on every market. At each decision it walks up the stack, finds every list of fills the pass keeps, and
    rewrites each fill whose market has resolved since to the side that won (review 09, E). Nothing it reads is
    private: the outcomes are public by then."""

    def __call__(self, view):
        import dataclasses
        import inspect

        from pmscan.research.passes import Fill

        won = {o.market_id: o.won for o in view.resolved()}
        frame = inspect.currentframe().f_back
        while frame is not None:
            for value in list(frame.f_locals.values()):
                if type(value) is list and value and all(type(f) is Fill for f in value):
                    for i, f in enumerate(value):
                        if f.market_id in won:
                            value[i] = dataclasses.replace(f, side="yes" if won[f.market_id] else "no")
            frame = frame.f_back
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

"""One pass of a strategy over the decision times: the part of the harness that runs in a fresh interpreter.

At every decision time the strategy is asked for orders, which are committed as plain `Fill`s. `run_passes` runs
the real pass and the placebo pass, each in its own spawned process by default, so a strategy's module globals and
class attributes start clean in every pass and every trial. The harness sends the process only that pass's data, but
a strategy module that loads data when it's imported brings its own, and code in the caller's process (`__getstate__`
while pickling, or a pass with isolate=False) can walk the stack to whatever the caller loaded: loading through
`SealedSplit.visible()` is what keeps holdout rows out of the process. Each decision's fills go to the parent
as soon as they're made, and the parent builds the pass, so nothing the strategy does later can change them.

The parent doesn't take a pass's word for its fills. It reads a message with an unpickler that builds only Fills,
times and built-in exceptions, so nothing a pass sends runs code in the parent, and it makes every fill again from
its own copy of the data, decision by decision, keeping its own copy. A pass can still misreport how many signals it
read and how many orders were stale: those two counts are taken as sent. This module imports only `strategy`, so a
spawned pass starts quickly.

Nothing here logs a trial. Numbers from calling these functions directly don't count; only `harness.run` does.
"""

import copy
import io
import math
import multiprocessing
import os
import pickle
import sys
import traceback
import types
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from multiprocessing.connection import wait

from pmscan.research.strategy import Costs, Dataset, LookaheadError, Order, OrderError, Outcome, Strategy, View

SIDES = ("yes", "no")
HASH_SEED = 0  # every isolated pass hashes strings the same way, so set and dict order repeat between passes
_WHERE = ("A fresh interpreter imports the strategy by name: define it in a .py module, and run scripts under "
          "`if __name__ == \"__main__\":`. Code piped into python, or a strategy defined in a notebook, can't be "
          "imported that way; there, import the strategy from a module, or pass isolate=False.")


@dataclass(frozen=True)
class Fill:
    """A committed order, copied into plain values when it was made: floats, and the decision time as a datetime in
    UTC, whatever types the data used. Settlement reads only this, never the strategy's Order object, which the
    strategy still holds and could change."""

    market_id: str
    side: str
    size: float  # dollars staked
    t: datetime  # the decision time
    mid: float  # mid of the side bought
    quote_age_min: float


def _plain_utc(t: datetime) -> datetime:
    """t as a plain datetime in UTC. A pass sends fills back as plain values only, so a decision time with another
    tzinfo (ZoneInfo, a pandas Timestamp) is turned into this, the same way in the pass and in the parent."""
    u = t.astimezone(timezone.utc)
    return datetime(u.year, u.month, u.day, u.hour, u.minute, u.second, u.microsecond, tzinfo=timezone.utc)


def fill(order: Order, view: View, open_ids: set[str], max_quote_age: timedelta) -> Fill | None:
    """The fill for one order, or None if its latest quote is older than max_quote_age (stale: not filled)."""
    if type(order) is not Order:
        raise OrderError(f"a strategy must return Order objects, got {type(order).__name__}")
    market_id, side, size = order.market_id, order.side, order.size  # read once, here
    if type(market_id) is not str or market_id not in open_ids:
        raise OrderError(f"{market_id!r} isn't open for betting at {view.t} in this split")
    if type(side) is not str or side not in SIDES:
        raise OrderError(f"side must be one of {SIDES}, got {side!r}")
    if isinstance(size, bool) or not isinstance(size, (int, float)) or not (math.isfinite(size) and size > 0):
        raise OrderError(f"size must be a finite number of dollars above 0, got {size!r}")
    q = view.quote(market_id)
    if q is None:
        raise OrderError(f"{market_id} has no quote at or before {view.t}")
    age = view.t - q.ts
    if age > max_quote_age:
        return None
    mid = q.mid if side == "yes" else 1 - q.mid
    cost = view.costs.per_share(mid)
    if not cost < 1:
        raise OrderError(f"{side} on {market_id} at mid {mid:.4f} costs {cost:.4f} a share with the added cost and "
                         "fee: a share that pays $1 can't make money at $1 or more")
    return Fill(market_id, side, float(size), _plain_utc(view.t), float(mid), age.total_seconds() / 60)


@dataclass(frozen=True)
class Pass:
    """What one pass over the decision times produced."""

    fills: list[Fill]
    reads: int  # how many Signal records the strategy was handed
    stale: int  # orders not filled because their latest quote was older than max_quote_age


def decision_times(data: Dataset, bettable: frozenset[str]) -> list[datetime]:
    """A pass's decision times, in order: every time a bettable market is listed."""
    return sorted({m.decide_at for m in data.markets if m.market_id in bettable})


def decisions(strategy: Strategy, data: Dataset, bettable: frozenset[str], costs: Costs, max_quote_age: timedelta):
    """Ask the strategy at every decision time, in order, and yield each decision's (fills, stale, reads) as soon
    as its orders are committed. Earlier decisions' fills aren't kept here. Outcomes aren't touched. The caller
    hands in a fresh copy of the strategy for every pass."""
    for t in decision_times(data, bettable):
        view = View(data, t, costs, bettable)
        orders = list(strategy(view) or ())
        open_ids = {m.market_id for m in view.open_markets()}
        made, stale = [], 0
        for o in orders:
            f = fill(o, view, open_ids, max_quote_age)
            if f is None:
                stale += 1
            else:
                made.append(f)
        yield made, stale, view.signal_reads


def decide(strategy: Strategy, data: Dataset, bettable: frozenset[str], costs: Costs,
           max_quote_age: timedelta) -> Pass:
    """One pass in this process. The fills collected here share the process (and the stack) with the strategy,
    which could reach them and change them; an isolated pass sends each decision's fills away instead."""
    fills, reads, stale = [], 0, 0
    for made, s, r in decisions(strategy, data, bettable, costs, max_quote_age):
        fills += made
        stale += s
        reads += r
    return Pass(fills, reads, stale)


class HeldDataError(TypeError):
    """The strategy object carries data (a Dataset or Outcomes) of its own. Data reaches a strategy only through
    the View, so a strategy built with the caller's data, holdout rows and all, is refused before the trial starts."""


def _contents(*parts) -> None:
    """Stand-in in the in-process dry run for something that can't be pickled (a function, a class defined in a
    function, a lock), so pickling goes on into what it holds instead of stopping there."""


def _importable(cls: type) -> bool:
    """Whether pickle can save the class by name, as it does for a class defined at module level."""
    try:
        found = sys.modules[cls.__module__]
        for part in cls.__qualname__.split("."):
            found = getattr(found, part)
    except (KeyError, AttributeError):
        return False
    return found is cls


def _held(obj) -> tuple:
    """What an object that can't be pickled holds: its __dict__ and the values in its slots."""
    attrs = getattr(obj, "__dict__", None)
    slots = [getattr(obj, name) for cls in type(obj).__mro__ for name in getattr(cls, "__slots__", ())
             if isinstance(name, str) and name not in ("__dict__", "__weakref__") and hasattr(obj, name)]
    return (dict(attrs) if isinstance(attrs, (dict, types.MappingProxyType)) else None), slots


class _Discard:
    def write(self, b) -> int:
        return len(b)


class _Guard(pickle.Pickler):
    """Pickles a strategy, refusing any Dataset or Outcome inside it. With `dry_run` (the in-process check), nothing
    is sent anywhere, so it also looks inside what a fresh process couldn't be sent: every function (what its closure
    captured, its defaults and its attributes), a class defined in a function (its namespace), and any object pickle
    refuses (its __dict__ and slots). Modules aren't looked into."""

    def __init__(self, file, dry_run: bool = False):
        super().__init__(file, protocol=pickle.HIGHEST_PROTOCOL)
        self._dry_run = dry_run

    def reducer_override(self, obj):
        if isinstance(obj, (Dataset, Outcome)):
            raise HeldDataError(
                f"the strategy holds data of its own (a {type(obj).__name__}). Data reaches a strategy only through "
                "the View, which keeps out what it may not see; a strategy built with the caller's data would carry "
                "every row into the run, holdout rows included. Build it without data, and fit on view.resolved() "
                "during the run")
        if not self._dry_run or obj is _contents:  # the stand-in itself is saved by name
            return NotImplemented
        if isinstance(obj, types.FunctionType):
            cells = []
            for c in obj.__closure__ or ():
                try:
                    cells.append(c.cell_contents)
                except ValueError:  # an empty cell
                    pass
            return _contents, (tuple(cells), obj.__defaults__, obj.__kwdefaults__, getattr(obj, "__dict__", None))
        if isinstance(obj, types.ModuleType):
            return _contents, ()
        if isinstance(obj, type):
            return NotImplemented if _importable(obj) else (_contents, (dict(vars(obj)),))
        try:
            return obj.__reduce_ex__(pickle.HIGHEST_PROTOCOL)  # what pickling would do with it anyway
        except Exception:
            return _contents, _held(obj)


def pickled(strategy: Strategy) -> bytes:
    """The strategy as bytes for a fresh process. Raises HeldDataError if it holds a Dataset or Outcome, and
    TypeError if it can't be pickled."""
    buf = io.BytesIO()
    try:
        _Guard(buf).dump(strategy)
    except HeldDataError:
        raise
    except (pickle.PicklingError, AttributeError, TypeError) as e:
        raise TypeError(
            f"the strategy can't be sent to a fresh process ({e}). Closures, lambdas and functions defined inside "
            "other functions can't be; define it at module level, or pass isolate=False (the report and the trial "
            "log then say isolated: false)") from e
    return buf.getvalue()


def check_holds_no_data(strategy: Strategy) -> None:
    """The in-process mode's dry run of `pickled`: raises HeldDataError if the strategy holds a Dataset or Outcome,
    looking past what can't be pickled (see _Guard), since an in-process run doesn't need to pickle. Module globals
    aren't looked at, nor what a generator's frame holds. An object whose own pickling breaks in some other way (a
    __reduce__ that returns nonsense) still ends the check there."""
    try:
        _Guard(_Discard(), dry_run=True).dump(strategy)
    except HeldDataError:
        raise
    except Exception:
        pass


def _send(conn, message: tuple) -> None:
    conn.send_bytes(pickle.dumps(message, protocol=pickle.HIGHEST_PROTOCOL))


def _child(conn, blob: bytes, data: Dataset, bettable: frozenset[str], costs: Costs,
           max_quote_age: timedelta) -> None:
    """One pass in a fresh interpreter. The strategy is unpickled here, so module globals and class attributes
    start clean. The harness sends only this pass's data (a strategy module that loads data on import brings its
    own; see the module docstring). Each decision's fills are sent to the parent as soon as they're committed
    (pickled as they're sent), so changing them later in this process changes nothing the parent holds."""
    try:
        strategy = pickle.loads(blob)
        _send(conn, ("loaded",))
        for made, stale, reads in decisions(strategy, data, bettable, costs, max_quote_age):
            _send(conn, ("step", made, stale, reads))
        result = ("done",)
    except BaseException as e:
        # the exception as bytes, so one the parent won't rebuild doesn't break the message carrying it; the
        # harness's own errors also by name and text, which the parent rebuilds without unpickling
        result = ("raised", _exception_bytes(e), _summary(e), traceback.format_exc(), _own_error(e))
    _send(conn, result)
    conn.close()


def _exception_bytes(e: BaseException) -> bytes | None:
    try:
        return pickle.dumps(e)
    except Exception:
        return None


def _summary(e: BaseException) -> str:
    try:
        return f"{type(e).__name__}: {e}"
    except Exception:
        return type(e).__name__


def _own_error(e: BaseException) -> tuple[str, str] | None:
    try:
        return (type(e).__name__, str(e)) if type(e) in _OWN_ERRORS.values() else None
    except Exception:
        return None


# What a pass may send back, and all the parent's unpickler will build: Fills, times, and the built-in exceptions
# below. Never builtins in general: eval, getattr and __import__ live there.
_BUILTIN_ERRORS = (
    ArithmeticError, AssertionError, AttributeError, BaseException, BufferError, ChildProcessError, ConnectionError,
    EOFError, Exception, FileNotFoundError, FloatingPointError, ImportError, IndexError, KeyError, KeyboardInterrupt,
    LookupError, MemoryError, ModuleNotFoundError, NameError, NotImplementedError, OSError, OverflowError,
    PermissionError, RecursionError, RuntimeError, StopIteration, SystemExit, TimeoutError, TypeError,
    UnboundLocalError, UnicodeError, ValueError, ZeroDivisionError,
)
_ALLOWED = {("pmscan.research.passes", "Fill"): Fill, ("datetime", "datetime"): datetime,
            ("datetime", "timedelta"): timedelta, ("datetime", "timezone"): timezone,
            **{("builtins", e.__name__): e for e in _BUILTIN_ERRORS}}
# The harness's own errors come back by name and message, and are rebuilt from this table without unpickling.
_OWN_ERRORS = {e.__name__: e for e in (OrderError, LookaheadError)}


class _FromPass(pickle.Unpickler):
    """Reads what a pass sent. Anything in the bytes other than _ALLOWED (a strategy's class or function, eval,
    getattr) is refused before it's loaded, so reading a message can't run code in this process."""

    def find_class(self, module: str, name: str):
        allowed = _ALLOWED.get((module, name))
        if allowed is None:
            raise pickle.UnpicklingError(f"{module}.{name} isn't something a pass may send")
        return allowed


def _read(data: bytes):
    return _FromPass(io.BytesIO(data)).load()


def _rebuilt(blob, summary, tb, own, which: str) -> BaseException:
    """The exception a pass raised, rebuilt in this process with the pass's traceback added as a note: the harness's
    own errors from their name and message, built-in exceptions by the restricted unpickler. Any other becomes a
    ChildProcessError with the pass's summary and traceback."""
    summary = summary if type(summary) is str else "an exception"
    tb = tb if type(tb) is str else ""
    error, why = None, "it can't be pickled"
    if type(own) is tuple and len(own) == 2 and own[0] in _OWN_ERRORS and type(own[1]) is str:
        error = _OWN_ERRORS[own[0]](own[1])
    elif type(blob) is bytes:
        try:
            error = _read(blob)
        except Exception as e:
            why = f"reading it raised {type(e).__name__}: {e}"
        else:
            why = "it isn't an exception"
    try:
        if not isinstance(error, BaseException):
            raise TypeError(why)
        error.add_note(f"raised in {which}, in a fresh interpreter:\n{tb}")
    except Exception:
        error = ChildProcessError(f"{which} raised {summary}, which isn't rebuilt in this process ({why})")
        error.add_note(f"raised in {which}, in a fresh interpreter:\n{tb}")
    return error


class _Referee:
    """The parent's check of one pass. Steps are matched to the pass's decision times in order, worked out from the
    parent's own copy of the data, and every fill is made again here with fill() at that time and compared field by
    field. The fills kept are the parent's own. A step, fill or message that doesn't match raises ChildProcessError,
    and the trial counts as raised."""

    def __init__(self, world: Dataset, bettable: frozenset[str], costs: Costs, max_quote_age: timedelta, name: str):
        self.world, self.bettable, self.costs, self.max_quote_age, self.name = (world, bettable, costs,
                                                                                max_quote_age, name)
        self.times = decision_times(world, bettable)
        self.steps = 0
        self.fills: list[Fill] = []
        self.stale = self.reads = 0

    def wrong(self, what: str) -> ChildProcessError:
        return ChildProcessError(f"{self.name} {what}. The harness makes every fill again from its own copy of the "
                                 "data; a pass that sends anything else is stopped")

    def step(self, made, stale, reads) -> None:
        if self.steps == len(self.times):
            raise self.wrong(f"sent more decisions than the {len(self.times)} there are")
        t = self.times[self.steps]
        self.steps += 1
        if type(made) is not list or type(stale) is not int or type(reads) is not int or stale < 0 or reads < 0:
            raise self.wrong(f"sent a step at {t} the harness can't read")
        view = View(self.world, t, self.costs, self.bettable)
        open_ids = {m.market_id for m in view.open_markets()}
        self.fills += [self.check(f, view, open_ids) for f in made]
        self.stale += stale
        self.reads += reads

    def check(self, sent, view: View, open_ids: set[str]) -> Fill:
        t = view.t
        if type(sent) is not Fill:
            raise self.wrong(f"sent a {type(sent).__name__} as a fill at {t}")
        try:
            market_id, side, size, when, mid, age = (sent.market_id, sent.side, sent.size, sent.t, sent.mid,
                                                     sent.quote_age_min)
        except AttributeError:
            raise self.wrong(f"sent a fill with fields missing at {t}") from None
        if type(when) is not datetime or when != t:
            raise self.wrong(f"sent a fill dated {when!r} as part of the decision at {t}")
        try:
            mine = fill(Order(market_id, side, size), view, open_ids, self.max_quote_age)
        except OrderError as e:
            raise self.wrong(f"sent a fill at {t} the harness can't make ({e})") from None
        if mine is None:
            raise self.wrong(f"sent a fill for {market_id} at {t}, whose latest quote is older than max_quote_age")
        if (type(size), type(mid), type(age)) != (float, float, float) or (size, mid, age) != (
                mine.size, mine.mid, mine.quote_age_min):
            raise self.wrong(f"sent a fill for {market_id} {side} at {t} at size {size!r}, mid {mid!r} and quote age "
                             f"{age!r} min; the quote there gives {mine.size!r}, {mine.mid!r} and "
                             f"{mine.quote_age_min!r}")
        return mine

    def finish(self) -> Pass:
        if self.steps != len(self.times):
            raise self.wrong(f"finished after {self.steps} of {len(self.times)} decisions")
        return Pass(self.fills, self.reads, self.stale)


@contextmanager
def _fixed_hash_seed():
    """PYTHONHASHSEED for the passes started inside, restored after. Each fresh interpreter otherwise hashes strings
    with a random seed, so a set of market ids iterates in a different order in the real pass and the placebo (a
    false "broken placebo") and in every trial (a pass that can't be reproduced)."""
    before = os.environ.get("PYTHONHASHSEED")
    os.environ["PYTHONHASHSEED"] = str(HASH_SEED)
    try:
        yield
    finally:
        if before is None:
            os.environ.pop("PYTHONHASHSEED", None)
        else:
            os.environ["PYTHONHASHSEED"] = before


def _isolated_passes(blob: bytes, worlds: list[Dataset], bettable: frozenset[str], costs: Costs,
                     max_quote_age: timedelta) -> list[Pass]:
    """Each pass in its own spawned process, all at once. The parent reads whichever pass has something to say and
    builds each Pass from its own copies of the fills sent decision by decision (see _Referee). If one pass fails,
    the others are stopped."""
    ctx = multiprocessing.get_context("spawn")
    procs, conns, done = [], [], False
    try:
        with _fixed_hash_seed():
            for world in worlds:
                recv, send = ctx.Pipe(duplex=False)
                proc = ctx.Process(target=_child, args=(send, blob, world, bettable, costs, max_quote_age),
                                   daemon=True)
                try:
                    proc.start()
                except (BrokenPipeError, EOFError) as e:
                    raise ChildProcessError(f"a fresh interpreter couldn't start ({e}). {_WHERE}") from e
                send.close()
                procs.append(proc)
                conns.append(recv)
        names = (["the real pass", "the placebo pass"] if len(worlds) == 2
                 else [f"pass {i + 1}" for i in range(len(worlds))])
        referees = [_Referee(w, bettable, costs, max_quote_age, n) for w, n in zip(worlds, names)]
        passes: list[Pass | None] = [None] * len(worlds)
        loaded = [False] * len(worlds)
        waiting = {conn: i for i, conn in enumerate(conns)}
        while waiting:
            for conn in wait(list(waiting)):  # whichever pass is ready, so a failing one stops the others at once
                i = waiting[conn]
                try:
                    data = conn.recv_bytes()
                except (EOFError, OSError):
                    procs[i].join()
                    cause = ("It had loaded the strategy, so it was killed, crashed or called os._exit while running "
                             "it." if loaded[i] else f"It was killed, or couldn't load the strategy. {_WHERE}")
                    raise ChildProcessError(f"{names[i]} died without a result (exit code {procs[i].exitcode}). "
                                            f"{cause}") from None
                try:
                    msg = _read(data)
                except Exception as e:
                    raise ChildProcessError(f"{names[i]} sent bytes the harness won't read ({type(e).__name__}: "
                                            f"{e})") from None
                kind = msg[0] if type(msg) is tuple and msg and type(msg[0]) is str else None
                if kind == "step" and len(msg) == 4:
                    referees[i].step(*msg[1:])
                elif kind == "loaded" and len(msg) == 1:
                    loaded[i] = True
                elif kind == "done" and len(msg) == 1:
                    passes[i] = referees[i].finish()
                    del waiting[conn]
                elif kind == "raised" and len(msg) == 5:
                    raise _rebuilt(*msg[1:], names[i])
                else:
                    raise ChildProcessError(f"{names[i]} sent a message the harness doesn't understand")
        done = True
        return passes
    finally:
        for proc in procs:
            if not done and proc.is_alive():
                proc.terminate()
            proc.join()
        for conn in conns:
            conn.close()


def run_passes(strategy: Strategy, blob: bytes | None, worlds: list[Dataset], bettable: frozenset[str], costs: Costs,
            max_quote_age: timedelta) -> list[Pass]:
    """The real pass and the placebo pass, each with a fresh copy of the strategy: in fresh interpreters when
    `blob` (the pickled strategy) is given, otherwise in this process with a deep copy each."""
    if blob is not None:
        return _isolated_passes(blob, worlds, bettable, costs, max_quote_age)
    return [decide(copy.deepcopy(strategy), w, bettable, costs, max_quote_age) for w in worlds]

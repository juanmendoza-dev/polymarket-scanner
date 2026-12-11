"""One pass of a strategy over the decision times: the part of the harness that runs in a fresh interpreter.

At every decision time the strategy is asked for orders, which are committed as plain `Fill`s. `run_passes` runs
the real pass and the placebo pass, each in its own spawned process by default, so a strategy's module globals and
class attributes start clean in every pass and every trial. The harness sends the process only that pass's data, but
a strategy module that loads data when it's imported brings its own, and code in the caller's process (`__getstate__`
while pickling, or a pass with isolate=False) can walk the stack to whatever the caller loaded: loading through
`SealedSplit.visible()` is what keeps holdout rows out of the process. Each decision's fills go to the parent
as soon as they're made, and the parent builds the pass, so nothing the strategy does later can change them. This
module imports only `strategy`, so a spawned pass starts quickly.

Nothing here logs a trial. Numbers from calling these functions directly don't count; only `harness.run` does.
"""

import copy
import io
import math
import multiprocessing
import os
import pickle
import traceback
import types
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from multiprocessing.connection import wait

from pmscan.research.strategy import Costs, Dataset, Order, OrderError, Outcome, Strategy, View

SIDES = ("yes", "no")
HASH_SEED = 0  # every isolated pass hashes strings the same way, so set and dict order repeat between passes
_WHERE = ("A fresh interpreter imports the strategy by name: define it in a .py module, and run scripts under "
          "`if __name__ == \"__main__\":`. Code piped into python, or a strategy defined in a notebook, can't be "
          "imported that way; there, import the strategy from a module, or pass isolate=False.")


@dataclass(frozen=True)
class Fill:
    """A committed order, copied into plain values when it was made. Settlement reads only this, never the
    strategy's Order object, which the strategy still holds and could change."""

    market_id: str
    side: str
    size: float  # dollars staked
    t: datetime  # the decision time
    mid: float  # mid of the side bought
    quote_age_min: float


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
    return Fill(market_id, side, float(size), view.t, mid, age.total_seconds() / 60)


@dataclass(frozen=True)
class Pass:
    """What one pass over the decision times produced."""

    fills: list[Fill]
    reads: int  # how many Signal records the strategy was handed
    stale: int  # orders not filled because their latest quote was older than max_quote_age


def decisions(strategy: Strategy, data: Dataset, bettable: frozenset[str], costs: Costs, max_quote_age: timedelta):
    """Ask the strategy at every decision time, in order, and yield each decision's (fills, stale, reads) as soon
    as its orders are committed. Earlier decisions' fills aren't kept here. Outcomes aren't touched. The caller
    hands in a fresh copy of the strategy for every pass."""
    for t in sorted({m.decide_at for m in data.markets if m.market_id in bettable}):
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


def _closure_contents(*parts) -> None:
    """Stand-in for a closure in the in-process dry run, so pickling goes on into what the closure captured."""


class _Discard:
    def write(self, b) -> int:
        return len(b)


class _Guard(pickle.Pickler):
    """Pickles a strategy, refusing any Dataset or Outcome inside it. With `closures`, it also looks into what
    closures captured (they can't be sent to a fresh process, but the in-process dry run can check them)."""

    def __init__(self, file, closures: bool = False):
        super().__init__(file, protocol=pickle.HIGHEST_PROTOCOL)
        self._closures = closures

    def reducer_override(self, obj):
        if isinstance(obj, (Dataset, Outcome)):
            raise HeldDataError(
                f"the strategy holds data of its own (a {type(obj).__name__}). Data reaches a strategy only through "
                "the View, which keeps out what it may not see; a strategy built with the caller's data would carry "
                "every row into the run, holdout rows included. Build it without data, and fit on view.resolved() "
                "during the run")
        if self._closures and isinstance(obj, types.FunctionType) and obj.__closure__:
            cells = []
            for c in obj.__closure__:
                try:
                    cells.append(c.cell_contents)
                except ValueError:  # an empty cell
                    pass
            return _closure_contents, (tuple(cells), obj.__defaults__, obj.__kwdefaults__)
        return NotImplemented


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
    """The in-process mode's dry run of `pickled`: raises HeldDataError if the strategy, or what its closures
    captured, holds a Dataset or Outcome. Anything else that stops pickling (a lock, a generator, a function defined
    inside a closure's cell) is ignored, because an in-process run doesn't need to pickle; the check then stops
    there. Module globals aren't looked at."""
    try:
        _Guard(_Discard(), closures=True).dump(strategy)
    except HeldDataError:
        raise
    except Exception:
        pass


def _child(conn, blob: bytes, data: Dataset, bettable: frozenset[str], costs: Costs,
           max_quote_age: timedelta) -> None:
    """One pass in a fresh interpreter. The strategy is unpickled here, so module globals and class attributes
    start clean. The harness sends only this pass's data (a strategy module that loads data on import brings its
    own; see the module docstring). Each decision's fills are sent to the parent
    as soon as they're committed (pickled as they're sent), so changing them later in this process changes nothing
    the parent holds."""
    try:
        strategy = pickle.loads(blob)
        conn.send(("loaded",))
        for made, stale, reads in decisions(strategy, data, bettable, costs, max_quote_age):
            conn.send(("step", made, stale, reads))
        result = ("done",)
    except BaseException as e:
        # sent as bytes, so an exception the parent can't rebuild doesn't break the message carrying it
        result = ("raised", _exception_bytes(e), _summary(e), traceback.format_exc())
    conn.send(result)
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


def _rebuilt(blob: bytes | None, summary: str, tb: str, which: str) -> BaseException:
    """The exception a pass raised, rebuilt in this process with the pass's traceback added as a note. One that
    can't be rebuilt (it can't be pickled, or its __init__ wants other arguments) becomes a ChildProcessError
    that names it."""
    error, why = None, "it can't be pickled"
    if blob is not None:
        try:
            error = pickle.loads(blob)
        except Exception as e:
            why = f"rebuilding it raised {type(e).__name__}: {e}"
    if not isinstance(error, BaseException):
        error = ChildProcessError(f"{which} raised {summary}, which can't be rebuilt in this process ({why})")
    error.add_note(f"raised in {which}, in a fresh interpreter:\n{tb}")
    return error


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
    builds each Pass from the fills sent decision by decision. If one pass fails, the others are stopped."""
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
        fills: list[list[Fill]] = [[] for _ in worlds]
        stale, reads, loaded = [0] * len(worlds), [0] * len(worlds), [False] * len(worlds)
        waiting = {conn: i for i, conn in enumerate(conns)}
        while waiting:
            for conn in wait(list(waiting)):  # whichever pass is ready, so a failing one stops the others at once
                i = waiting[conn]
                try:
                    msg = conn.recv()
                except EOFError:
                    procs[i].join()
                    cause = ("It had loaded the strategy, so it was killed, crashed or called os._exit while running "
                             "it." if loaded[i] else f"It was killed, or couldn't load the strategy. {_WHERE}")
                    raise ChildProcessError(f"{names[i]} died without a result (exit code {procs[i].exitcode}). "
                                            f"{cause}") from None
                if msg[0] == "step":
                    fills[i] += msg[1]
                    stale[i] += msg[2]
                    reads[i] += msg[3]
                elif msg[0] == "loaded":
                    loaded[i] = True
                elif msg[0] == "done":
                    del waiting[conn]
                else:
                    _, blob_e, summary, tb = msg
                    raise _rebuilt(blob_e, summary, tb, names[i])
        done = True
        return [Pass(f, r, s) for f, r, s in zip(fills, reads, stale)]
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

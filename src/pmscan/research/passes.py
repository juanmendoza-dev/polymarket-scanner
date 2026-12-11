"""One pass of a strategy over the decision times: the part of the harness that runs in a fresh interpreter.

`decide` asks the strategy at every decision time and commits its orders as plain `Fill`s. `run_passes` runs the
real pass and the placebo pass, each in its own spawned process by default, so a strategy's module globals and class
attributes start clean in every pass and every trial, and nothing but that pass's data is in the process. This
module imports only `strategy`, so a spawned pass starts quickly.

Nothing here logs a trial. Numbers from calling these functions directly don't count; only `harness.run` does.
"""

import copy
import io
import math
import multiprocessing
import pickle
import traceback
import types
from dataclasses import dataclass
from datetime import datetime, timedelta

from pmscan.research.strategy import Costs, Dataset, Order, OrderError, Outcome, Strategy, View

SIDES = ("yes", "no")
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


def decide(strategy: Strategy, data: Dataset, bettable: frozenset[str], costs: Costs,
           max_quote_age: timedelta) -> Pass:
    """Ask the strategy at every decision time and commit its orders. Outcomes aren't touched here. The caller
    hands in a fresh copy of the strategy for every pass."""
    times = sorted({m.decide_at for m in data.markets if m.market_id in bettable})
    fills, reads, stale = [], 0, 0
    for t in times:
        view = View(data, t, costs, bettable)
        orders = list(strategy(view) or ())
        open_ids = {m.market_id for m in view.open_markets()}
        for o in orders:
            f = fill(o, view, open_ids, max_quote_age)
            if f is None:
                stale += 1
            else:
                fills.append(f)
        reads += view.signal_reads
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
    start clean, and nothing but this pass's data is in the process."""
    try:
        result = ("ok", decide(pickle.loads(blob), data, bettable, costs, max_quote_age), "")
    except BaseException as e:
        result = ("raised", e, traceback.format_exc())
    try:
        conn.send(result)
    except Exception:  # an exception that can't be pickled
        conn.send(("raised", RuntimeError(f"{type(result[1]).__name__}: {result[1]}"), result[2]))
    conn.close()


def _isolated_passes(blob: bytes, worlds: list[Dataset], bettable: frozenset[str], costs: Costs,
                     max_quote_age: timedelta) -> list[Pass]:
    """Each pass in its own spawned process, all at once. If one fails, the others are stopped."""
    ctx = multiprocessing.get_context("spawn")
    procs, conns, done = [], [], False
    try:
        for world in worlds:
            recv, send = ctx.Pipe(duplex=False)
            proc = ctx.Process(target=_child, args=(send, blob, world, bettable, costs, max_quote_age), daemon=True)
            try:
                proc.start()
            except (BrokenPipeError, EOFError) as e:
                raise ChildProcessError(f"a fresh interpreter couldn't start ({e}). {_WHERE}") from e
            send.close()
            procs.append(proc)
            conns.append(recv)
        out = []
        for proc, conn in zip(procs, conns):
            try:
                kind, value, tb = conn.recv()
            except EOFError:
                proc.join()
                raise ChildProcessError(f"an isolated pass died without a result (exit code {proc.exitcode}). "
                                        f"{_WHERE}")
            if kind == "raised":
                value.add_note(f"raised in the isolated pass:\n{tb}")
                raise value
            out.append(value)
        done = True
        return out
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

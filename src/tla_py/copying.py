"""Copies of what Python's copy refuses: a state holds one copy of every object, and many hold a lock or a module.

A lock is only free or held, a view of a dict only what it shows, and a module is the same one everywhere. A task, a
future or a generator can't be copied so that it goes on: the search replays the steps that made it instead. For a
trace it is copied as what it shows.
"""

import asyncio
import contextlib
import contextvars
import copyreg
import gc
import threading
import types
from collections.abc import Callable, Iterator

LOCK = type(threading.Lock())
RE_ENTRANT_LOCK = type(threading.RLock())
LOCKS = (LOCK, RE_ENTRANT_LOCK)


def times_held(lock: object) -> int:
    """How often a lock is held: by anyone for a plain one, by this thread for a re-entrant one."""
    if isinstance(lock, RE_ENTRANT_LOCK):
        return lock._recursion_count()  # type: ignore[attr-defined]
    return int(lock.locked())  # type: ignore[attr-defined]


def viewed(view: types.MappingProxyType) -> object:
    """The very dict a read-only view shows: a copy of both must still show changes to it."""
    return gc.get_referents(view)[0]


def _lock_again(make: Callable[[], object], times: int) -> object:
    lock = make()
    for _ in range(times):
        lock.acquire()  # type: ignore[attr-defined]
    return lock


class Shown:
    """What stands in a trace for something alive: a task, a future, a generator."""

    def __init__(self, text: str, order: int, outcome: str) -> None:
        self.text = text
        self.order = order
        self.outcome = outcome

    def __repr__(self) -> str:
        return self.text

    def __hash__(self) -> int:
        # A set of tasks is shown in the order they were created in.
        return self.order

    def done(self) -> bool:
        return self.outcome != "pending"

    def cancelled(self) -> bool:
        return self.outcome == "cancelled"


_is_showing = False


@contextlib.contextmanager
def as_shown() -> Iterator[None]:
    """Within the block a copy of something alive is what it shows; elsewhere it is refused, as Python does."""
    global _is_showing
    previous, _is_showing = _is_showing, True
    try:
        yield
    finally:
        _is_showing = previous


def shown_when_alive(*kinds: type) -> None:
    for kind in kinds:
        copyreg.pickle(kind, _shown)  # type: ignore[arg-type]


def _shown(value: object) -> tuple[type[Shown], tuple[str, int, str]]:
    if not _is_showing:
        raise TypeError(f"cannot copy a live {type(value).__name__}")
    outcome = _outcome(value) if isinstance(value, asyncio.Future) else ""
    code = value.get_coro() if isinstance(value, asyncio.Task) else value
    name = f" {code.__qualname__}()" if hasattr(code, "__qualname__") else ""
    kind = "task" if isinstance(value, asyncio.Task) else "future" if outcome else type(value).__name__
    text = f"<{kind}{name}{f' {outcome}' if outcome else ''}>"
    return Shown, (text, getattr(value, "order", 0), outcome)


def _outcome(future: asyncio.Future) -> str:
    if not future.done():
        return "pending"
    if future.cancelled():
        return "cancelled"
    # The private field: exception() would mark the error as seen.
    return "done" if future._exception is None else f"raised {type(future._exception).__name__}"  # type: ignore[attr-defined]


copyreg.pickle(LOCK, lambda lock: (_lock_again, (threading.Lock, times_held(lock))))
copyreg.pickle(RE_ENTRANT_LOCK, lambda lock: (_lock_again, (threading.RLock, times_held(lock))))
copyreg.pickle(types.MappingProxyType, lambda view: (types.MappingProxyType, (viewed(view),)))
# A name instead of a recipe means the thing itself.
copyreg.pickle(types.ModuleType, lambda module: module.__name__)


def never_copied(kind: type) -> None:
    """Have every copy hold the thing itself, as the event loop is the same one in every state."""
    copyreg.pickle(kind, lambda value: kind.__name__)  # type: ignore[arg-type, return-value]


shown_when_alive(asyncio.Future, asyncio.Task, asyncio.tasks._GatheringFuture, contextvars.Context)  # type: ignore[attr-defined]
shown_when_alive(types.CoroutineType, types.GeneratorType, types.AsyncGeneratorType)

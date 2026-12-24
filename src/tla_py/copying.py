"""Copies of what Python's copy refuses: a state holds one copy of every object, and many hold a lock or a module.

A lock is only free or held, a view of a dict only what it shows, and a module is the same one everywhere.
"""

import copyreg
import threading
import types
from collections.abc import Callable

LOCK = type(threading.Lock())
RE_ENTRANT_LOCK = type(threading.RLock())
LOCKS = (LOCK, RE_ENTRANT_LOCK)


def times_held(lock: object) -> int:
    """How often a lock is held: by anyone for a plain one, by this thread for a re-entrant one."""
    if isinstance(lock, RE_ENTRANT_LOCK):
        return lock._recursion_count()  # type: ignore[attr-defined]
    return int(lock.locked())  # type: ignore[attr-defined]


def _lock_again(make: Callable[[], object], times: int) -> object:
    lock = make()
    for _ in range(times):
        lock.acquire()  # type: ignore[attr-defined]
    return lock


copyreg.pickle(LOCK, lambda lock: (_lock_again, (threading.Lock, times_held(lock))))
copyreg.pickle(RE_ENTRANT_LOCK, lambda lock: (_lock_again, (threading.RLock, times_held(lock))))
copyreg.pickle(types.MappingProxyType, lambda view: (types.MappingProxyType, (dict(view),)))
# A name instead of a recipe means the thing itself.
copyreg.pickle(types.ModuleType, lambda module: module.__name__)

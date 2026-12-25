"""Every kind of thing a task can hold or share, for the tests that ask whether a change to it is seen."""

from dataclasses import dataclass

IMPORTS = """import array
import asyncio
import collections
import contextvars
import dataclasses
import datetime
import enum
import functools
import io
import itertools
import random
import threading
import types
import weakref

import fakeredis

import tla_py as tla

r = fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)
tla.environment(r)
name = contextvars.ContextVar("name", default="")
"""


@dataclass(frozen=True)
class Kind:
    """How to make a thing, change it, and see whether it has changed; and the classes and functions this takes."""

    make: str
    change: str
    has_changed: str
    helpers: str = ""
    # Module state is copied, which not every kind of thing can be.
    fits_module_state: bool = True
    # What the message says when tla-py can't tell all that a thing holds, and so stops the check.
    refused: str = ""


KINDS = {
    "a list": Kind("shared = []", "shared.append(1)", "bool(shared)"),
    "a list's own class": Kind("shared = Names()", "shared.append(1)", "bool(shared)", "class Names(list): ..."),
    "a dataclass": Kind(
        "shared = Count()", "shared.n += 1", "shared.n == 1", "@dataclasses.dataclass\nclass Count:\n    n: int = 0"
    ),
    "a class with slots": Kind(
        "shared = Count(); shared.n = 0", "shared.n = 1", "shared.n == 1", 'class Count:\n    __slots__ = ("n",)'
    ),
    "a deque": Kind("shared = collections.deque()", "shared.append(1)", "bool(shared)"),
    "a ChainMap": Kind("shared = collections.ChainMap({})", 'shared["a"] = 1', '"a" in shared'),
    "a bytearray": Kind("shared = bytearray()", "shared.append(1)", "bool(shared)"),
    "a StringIO": Kind("shared = io.StringIO()", 'shared.write("a")', 'shared.getvalue() == "a"'),
    "a BytesIO being read": Kind('shared = io.BytesIO(b"ab")', "shared.read(1)", 'shared.read(1) == b"b"'),
    "a view of a dict": Kind(
        "items = {}; shared = (types.MappingProxyType(items), items)",
        'shared[1]["a"] = 1',
        '"a" in shared[0]',
        fits_module_state=False,
    ),
    "an iterator": Kind("shared = iter([0, 1, 2])", "next(shared)", "next(shared) == 1"),
    "a counter": Kind("shared = itertools.count()", "next(shared)", "next(shared) == 1", fits_module_state=False),
    "a generator": Kind(
        "shared = _turns()",
        "next(shared)",
        "next(shared) == 1",
        "def _turns():\n    yield 0\n    yield 1\n    yield 2",
        fits_module_state=False,
    ),
    "an async generator": Kind(
        "shared = _turns()",
        "await anext(shared)",
        "await anext(shared) == 1",
        "async def _turns():\n    yield 0\n    yield 1\n    yield 2",
        fits_module_state=False,
    ),
    "an event": Kind("shared = asyncio.Event()", "shared.set()", "shared.is_set()"),
    "a queue": Kind("shared = asyncio.Queue()", "shared.put_nowait(1)", "not shared.empty()"),
    "a queue's open work": Kind(
        "shared = asyncio.Queue(); shared.put_nowait(1); shared.get_nowait()",
        "shared.task_done()",
        "shared._unfinished_tasks == 0",
    ),
    "a lock": Kind("shared = asyncio.Lock()", "await shared.acquire()", "shared.locked()"),
    "a semaphore": Kind("shared = asyncio.Semaphore(1)", "await shared.acquire()", "shared.locked()"),
    "a future": Kind(
        "shared = asyncio.get_running_loop().create_future()",
        "shared.set_result(1)",
        "shared.done()",
        fits_module_state=False,
    ),
    "a future's callback": Kind(
        "ran = []; shared = (ran, asyncio.get_running_loop().create_future());"
        " shared[1].add_done_callback(lambda _: ran.append(1))",
        "shared[1].set_result(1)",
        "bool(shared[0])",
        fits_module_state=False,
    ),
    "a call the loop makes soon": Kind(
        "shared = []", "asyncio.get_running_loop().call_soon(shared.append, 1)", "bool(shared)"
    ),
    "a task's name": Kind(
        "shared = asyncio.current_task()",
        'shared.set_name("other")',
        'shared.get_name() == "other"',
        fits_module_state=False,
    ),
    "a task's attribute": Kind(
        "shared = asyncio.current_task()", "shared.seen = 1", 'hasattr(shared, "seen")', fits_module_state=False
    ),
    "a future's attribute": Kind(
        "shared = asyncio.get_running_loop().create_future()",
        "shared.seen = 1",
        'hasattr(shared, "seen")',
        fits_module_state=False,
    ),
    "how often a task was cancelled": Kind(
        "shared = asyncio.current_task(); shared.cancel()\n"
        "    try:\n        await r.get('x')\n    except asyncio.CancelledError:\n        pass",
        "shared.uncancel()",
        "shared.cancelling() == 0",
        fits_module_state=False,
    ),
    "all of the loop's tasks": Kind(
        "shared = None",
        "asyncio.create_task(asyncio.sleep(0))",
        "len(asyncio.all_tasks()) > 3",
        fits_module_state=False,
    ),
    "a context variable": Kind("shared = None", 'name.set("ana")', 'name.get() == "ana"', fits_module_state=False),
    "a list in a context variable": Kind(
        "shared = None; name.set([])", "name.get().append(1)", "bool(name.get())", fits_module_state=False
    ),
    "a context": Kind(
        "shared = contextvars.copy_context()",
        'shared.run(name.set, "ana")',
        'shared.run(name.get) == "ana"',
        fits_module_state=False,
    ),
    "an error's notes": Kind('shared = ValueError("a")', 'shared.add_note("b")', 'hasattr(shared, "__notes__")'),
    "an error's arguments": Kind('shared = ValueError("a")', 'shared.args = ("b",)', 'shared.args == ("b",)'),
    "an error's cause": Kind(
        'shared = ValueError("a")', 'shared.__cause__ = KeyError("b")', "shared.__cause__ is not None"
    ),
    "an error's number": Kind('shared = OSError("a")', "shared.errno = 5", "shared.errno == 5"),
    "a lambda's attribute": Kind("shared = lambda: 0", "shared.seen = 1", 'hasattr(shared, "seen")'),
    "a function's default": Kind(
        "shared = _counting()",
        "shared(1)",
        "shared() == [1]",
        "def _counting():\n    def count(*n, seen=[].copy()):\n        seen.extend(n)\n        return seen\n"
        "    return count",
    ),
    "what two functions captured": Kind(
        "shared = _box()",
        "shared[0](1)",
        "shared[1]() == 1",
        "def _box():\n    held = 0\n    def put(n):\n        nonlocal held\n        held = n\n"
        "    return put, lambda: held",
    ),
    "a partial": Kind("shared = functools.partial(dict, {})", 'shared.args[0]["a"] = 1', "bool(shared.args[0])"),
    "a bound method": Kind("shared = [].append", "shared(1)", "bool(shared.__self__)"),
    "a class made in a call": Kind('shared = type("Made", (), {"n": 0})', "shared.n = 1", "shared.n == 1"),
    "a weak reference": Kind(
        "key = Key(); shared = (key, weakref.ref(key))",
        "shared[1]().n = 1",
        "shared[1]().n == 1",
        "class Key:\n    n = 0",
        fits_module_state=False,
    ),
    "a weak dictionary": Kind(
        "key = Key(); shared = (key, weakref.WeakKeyDictionary({key: 0}))",
        "shared[1][shared[0]] = 1",
        "shared[1][shared[0]] == 1",
        "class Key: ...",
        fits_module_state=False,
    ),
    "a functools cache": Kind(
        "shared = functools.lru_cache(lambda n: n)",
        "shared(1)",
        "shared.cache_info().currsize == 1",
        fits_module_state=False,
        refused="lru_cache",
    ),
    "a random number generator": Kind(
        "shared = random.Random(1)", "shared.random()", "shared.random() != random.Random(1).random()"
    ),
    "a pipeline": Kind("shared = r.pipeline()", 'shared.set("z", 1)', "len(shared) == 1", fits_module_state=False),
    "a random number generator's own class": Kind(
        "shared = Dice(1)",
        "shared.random()",
        "shared.random() != random.Random(1).random()",
        "class Dice(random.Random): ...",
    ),
    "a random number generator that says how to save it": Kind(
        "shared = Dice(1)",
        "shared.random()",
        "shared.random() != random.Random(1).random()",
        "class Dice(random.Random):\n    def getstate(self) -> tuple:\n        raise AssertionError('its code ran')",
        fits_module_state=False,
    ),
    "a class that says how to copy it": Kind(
        "shared = Log()",
        "shared.append(1)",
        "bool(shared)",
        "class Log(collections.deque):\n    def __reduce__(self):\n        raise AssertionError('its code ran')",
        refused="Log",
    ),
    "a deque's own class": Kind(
        "shared = Log(); shared.tag = 0", "shared.append(1)", "bool(shared)", "class Log(collections.deque): ..."
    ),
    "a task that refers to itself": Kind(
        "shared = asyncio.current_task(); shared.first = shared.second = shared.third = shared",
        "shared.seen = 1",
        'hasattr(shared, "seen")',
        fits_module_state=False,
    ),
    "a StringIO's own class": Kind(
        "shared = Log()", 'shared.write("a")', 'shared.getvalue() == "a"', "class Log(io.StringIO): ..."
    ),
    "a file read in blocks": Kind(
        'shared = io.BufferedReader(io.BytesIO(b"ab"))',
        "shared.read(1)",
        'shared.read(1) == b"b"',
        fits_module_state=False,
        refused="BufferedReader",
    ),
    "what a defaultdict makes": Kind(
        "shared = collections.defaultdict(int)", "shared.default_factory = str", "shared.default_factory is str"
    ),
    "the order of an OrderedDict": Kind(
        "shared = collections.OrderedDict(a=1, b=2)", 'shared.move_to_end("a")', 'next(iter(shared)) == "b"'
    ),
    "the order of a deque": Kind("shared = collections.deque([1, 2])", "shared.rotate(1)", "shared[0] == 2"),
    "a namespace": Kind("shared = types.SimpleNamespace(n=0)", "shared.n = 1", "shared.n == 1"),
    "a private slot": Kind(
        "shared = Count()",
        "shared.add()",
        "shared.total() == 1",
        "class Count:\n    __slots__ = ('__n',)\n\n    def __init__(self):\n        self.__n = 0\n\n"
        "    def add(self):\n        self.__n += 1\n\n    def total(self):\n        return self.__n",
    ),
    "an attribute of a dict": Kind(
        "shared = Bag()", "shared.seen = 1", 'hasattr(shared, "seen")', "class Bag(dict): ..."
    ),
    "an attribute of a date": Kind(
        "shared = Day(2026, 1, 1)", "shared.seen = 1", 'hasattr(shared, "seen")', "class Day(datetime.date): ..."
    ),
    "an attribute of a partial": Kind("shared = functools.partial(dict)", "shared.seen = 1", 'hasattr(shared, "seen")'),
    "an attribute of an event": Kind("shared = asyncio.Event()", "shared.seen = 1", 'hasattr(shared, "seen")'),
    "an attribute of a lock": Kind("shared = asyncio.Lock()", "shared.seen = 1", 'hasattr(shared, "seen")'),
    "a barrier": Kind("shared = asyncio.Barrier(2)", "await shared.abort()", "shared.broken", fits_module_state=False),
    "how often a thread's lock is held": Kind(
        "shared = threading.RLock(); shared.acquire()",
        "shared.acquire()",
        "[shared.release(), shared._is_owned()][1]",
        fits_module_state=False,
    ),
    "a call the loop makes later": Kind(
        "ran = []; shared = (ran, [asyncio.get_running_loop().call_later(5, ran.append, 0)])",
        "shared[1][0] = asyncio.get_running_loop().call_later(5, shared[0].append, 1)",
        "shared[1][0]._args == (1,)",
        fits_module_state=False,
    ),
    "an array": Kind(
        'shared = array.array("i")', "shared.append(1)", "len(shared) > 0", refused="array", fits_module_state=False
    ),
}

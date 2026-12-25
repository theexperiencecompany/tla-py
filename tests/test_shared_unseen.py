"""Whatever two tasks can share, a step that changes it is told apart from one that looks at it.

A state's key can't show all of a Python value, and skipping orders relies on what it shows. So each kind of thing
below is shared by two tasks, one of which changes it while the other looks at it, and both things the second can
see must be found: that it had changed, and that it hadn't.
"""

from dataclasses import dataclass
from pathlib import Path

import pytest

from tla_py import footprints
from tla_py.checker import check
from tla_py.model import load_model
from tla_py.named_state import NamedState
from tla_py.outside import forgetting_imports
from tla_py.tasks import UnkeyableValueError
from tla_py.verdict import Outcome, Result

HEADER = """import asyncio
import collections
import contextvars
import dataclasses
import enum
import functools
import io
import itertools
import random
import types
import weakref

import fakeredis

import tla_py as tla

r = fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)
tla.environment(r)
name = contextvars.ContextVar("name", default="")


def nothing_seen() -> bool:
    return tla.peek(r.get("seen")) is None

"""
TWO_TASKS = """
async def _change(shared: object) -> None:
    await r.get("x")
    {change}
    await r.get("x")


async def _look(shared: object) -> None:
    await r.get("y")
    has_changed = {has_changed}
    await r.get("y")
    if has_changed is {seen}:
        await r.set("seen", "1")


@tla.max_calls(1)
async def share() -> None:
    {make}
    context = contextvars.copy_context()
    changing = asyncio.create_task(_change(shared), context=context)
    looking = asyncio.create_task(_look(shared), context=context)
    await changing
    await looking
"""
TWO_REQUESTS = """
things: dict[str, object] = {{}}
is_under_way = False


@tla.max_calls(1)
async def change() -> None:
    global is_under_way
    {make}
    things["shared"] = shared
    is_under_way = True
    await r.get("x")
    {change}
    await r.get("x")


@tla.max_calls(1)
async def look() -> None:
    if not is_under_way:
        return
    shared = things.pop("shared")
    await r.get("y")
    has_changed = {has_changed}
    await r.get("y")
    if has_changed is {seen}:
        await r.set("seen", "1")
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
    ),
    "a random number generator": Kind(
        "shared = random.Random(1)", "shared.random()", "shared.random() != random.Random(1).random()"
    ),
    "a pipeline": Kind("shared = r.pipeline()", 'shared.set("z", 1)', "len(shared) == 1", fits_module_state=False),
}


def run(tmp_path: Path, source: str, *, skip_orders: bool = True) -> Result:
    path = tmp_path / "model.py"
    path.write_text(HEADER + source)
    return check(
        load_model(path),
        is_strict_throws=False,
        should_check_deadlock=False,
        max_states=20_000,
        max_tasks=2,
        max_faults=0,
        max_clock_steps=0,
        skip_orders=skip_orders,
    )


def source_of(kind: Kind, form: str, *, seen: bool) -> str:
    parts = {"make": kind.make, "change": kind.change, "has_changed": kind.has_changed, "seen": seen}
    return f"{kind.helpers}\n{form.format(**parts)}"


@pytest.mark.parametrize("seen", [True, False], ids=["changed", "as it was"])
@pytest.mark.parametrize("kind", KINDS.values(), ids=KINDS.keys())
def test_a_change_to_what_two_tasks_share_is_seen_and_not_seen(kind: Kind, seen: bool, tmp_path: Path):
    assert run(tmp_path, source_of(kind, TWO_TASKS, seen=seen)).outcome is Outcome.INVARIANT
    if kind.fits_module_state:
        assert run(tmp_path, source_of(kind, TWO_REQUESTS, seen=seen)).outcome is Outcome.INVARIANT


def test_without_who_holds_what_a_look_at_it_as_it_was_is_lost(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """The claim that a key shows every change to a thing, whoever holds it, is wrong for these."""
    monkeypatch.setattr(footprints.StepNote, "_changed_unseen", lambda *_: set())
    kinds = {name: kind for name, kind in KINDS.items() if kind.fits_module_state}
    lost = {
        name
        for name, kind in kinds.items()
        if run(tmp_path, source_of(kind, TWO_REQUESTS, seen=False)).outcome is Outcome.PASSED
    }
    assert lost >= {"a list", "a queue", "an error's notes", "an error's number", "a lambda's attribute"}


# ------------------------------------------------------------------- declared

DECLARED = """
class Kept:
    def __init__(self) -> None:
        self.items: list[int] = []


kept = {made}
tla.state(kept, name="kept")
is_under_way = False


@tla.max_calls(1)
async def change() -> None:
    global is_under_way
    is_under_way = True
    await r.get("x")
    {change}
    await r.get("x")
    {undo}


@tla.max_calls(1)
async def look() -> None:
    if is_under_way:
        await r.get("y")
        if {has_changed}:
            await r.set("seen", "1")
"""
STATE = {
    "a list": ("[]", "kept.append(1)", "kept.clear()", "kept"),
    "a dict": ("{}", 'kept["a"] = 1', "kept.clear()", "kept"),
    "a set": ("set()", "kept.add(1)", "kept.clear()", "kept"),
    "an object": ("Kept()", "kept.items.append(1)", "kept.items.clear()", "kept.items"),
    "a list in a list": ("[[]]", "kept[0].append(1)", "kept[0].clear()", "kept[0]"),
}


@pytest.mark.parametrize(("made", "change", "undo", "has_changed"), STATE.values(), ids=STATE.keys())
def test_a_change_to_declared_state_is_seen(made: str, change: str, undo: str, has_changed: str, tmp_path: Path):
    """Regression: of a list, dict or set given to tla_py.state(...), only the name was part of the state."""
    source = DECLARED.format(made=made, change=change, undo=undo, has_changed=has_changed)
    assert run(tmp_path, source, skip_orders=False).outcome is Outcome.INVARIANT
    result = run(tmp_path, source)
    assert result.outcome is Outcome.INVARIANT
    assert not result.why_every_order


IN_ANOTHER_MODULE = """
import kept_app as app

{declared}
is_under_way = False


@tla.max_calls(1)
async def change() -> None:
    global is_under_way
    is_under_way = True
    await r.get("x")
    {change}
    await r.get("x")
    {undo}


@tla.max_calls(1)
async def look() -> None:
    if is_under_way:
        await r.get("y")
        if {has_changed}:
            await r.set("seen", "1")
"""
IN_APP = {
    "a list": ("app.items.append(1)", "app.items.clear()", "app.items"),
    "a dict of lists": ('app.by_name["a"].append(1)', 'app.by_name["a"].clear()', 'app.by_name["a"]'),
    "a number": ("app.count += 1", "app.count = 0", "app.count"),
    "an object": ("app.service.items.append(1)", "app.service.items.clear()", "app.service.items"),
}


@pytest.mark.parametrize(
    "declared", ["", "tla.state(app.items, app.by_name, app.service)"], ids=["tracked", "declared"]
)
@pytest.mark.parametrize(("change", "undo", "has_changed"), IN_APP.values(), ids=IN_APP.keys())
def test_a_change_to_another_module_of_the_project_is_seen(
    change: str, undo: str, has_changed: str, declared: str, tmp_path: Path
):
    (tmp_path / "kept_app.py").write_text(
        "class Service:\n    def __init__(self):\n        self.items = []\n\n\n"
        'items = []\nby_name = {"a": []}\ncount = 0\nservice = Service()\n'
    )
    source = IN_ANOTHER_MODULE.format(declared=declared, change=change, undo=undo, has_changed=has_changed)
    with forgetting_imports():
        assert run(tmp_path, source, skip_orders=False).outcome is Outcome.INVARIANT
    with forgetting_imports():
        assert run(tmp_path, source).outcome is Outcome.INVARIANT


# ------------------------------------------------------------ reached by name

BY_NAME = """
{helpers}


@tla.max_calls(1)
async def change() -> None:
    await r.get("x")
    {change}
    await r.get("x")
    {undo}


@tla.max_calls(1)
async def look() -> None:
    await r.get("y")
    if {has_changed}:
        await r.set("seen", "1")
"""


@dataclass(frozen=True)
class Named:
    """Something only a name reaches: how to make it, change it, see that it changed, and change it back."""

    helpers: str
    change: str
    has_changed: str
    undo: str


NAMED = {
    "a class's attribute": Named(
        "class Limits:\n    most = 0", "Limits.most = 1", "Limits.most == 1", "Limits.most = 0"
    ),
    "an enum member's attribute": Named(
        "class Color(enum.Enum):\n    RED = 1\n\n\nColor.RED.seen = 0",
        "Color.RED.seen = 1",
        "Color.RED.seen == 1",
        "Color.RED.seen = 0",
    ),
    "a function's attribute": Named(
        "def _count(): ...\n\n\n_count.seen = []", "_count.seen.append(1)", "_count.seen", "_count.seen.clear()"
    ),
    "a function's own default": Named(
        "def _all(seen=[]):\n    return seen", "_all().append(1)", "_all()", "_all().clear()"
    ),
    "an error's notes": Named(
        "class Kept:\n    error = ValueError()\n    error.__notes__ = []",
        'Kept.error.add_note("a")',
        "Kept.error.__notes__",
        "Kept.error.__notes__.clear()",
    ),
    "the order of a dict": Named(
        'class Kept:\n    by_name = {"a": 1, "b": 2}',
        'Kept.by_name["a"] = Kept.by_name.pop("a")',
        'next(iter(Kept.by_name)) == "b"',
        'Kept.by_name["b"] = Kept.by_name.pop("b")',
    ),
    "a list replaced by an equal one": Named(
        "class Kept:\n    left = right = []",
        "Kept.left = []",
        "Kept.left is not Kept.right",
        "Kept.left = Kept.right",
    ),
    "a function's new default": Named(
        "def _limit(most=1):\n    return most",
        "_limit.__defaults__ = (2,)",
        "_limit() == 2",
        "_limit.__defaults__ = (1,)",
    ),
    "what a dict makes for a missing key": Named(
        "class Kept:\n    counts = collections.defaultdict(int)",
        "Kept.counts.default_factory = str",
        "Kept.counts.default_factory is str",
        "Kept.counts.default_factory = int",
    ),
    "an object that is a dict's key": Named(
        "class Key:\n    seen = False\n\n\nclass Kept:\n    by_key = {Key(): 0}",
        "next(iter(Kept.by_key)).seen = True",
        "next(iter(Kept.by_key)).seen",
        "next(iter(Kept.by_key)).seen = False",
    ),
    "where a file is read": Named(
        'class Kept:\n    file = io.StringIO("ab")', "Kept.file.read(1)", "Kept.file.tell()", "Kept.file.seek(0)"
    ),
    "what a decorator keeps": Named(
        "def _kept(run):\n    kept = []\n    return lambda: kept\n\n\n@_kept\ndef _all(): ...",
        "_all().append(1)",
        "_all()",
        "_all().clear()",
    ),
}


@pytest.mark.parametrize("name", NAMED)
def test_a_change_to_what_only_a_name_reaches_turns_skipping_off(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    named = NAMED[name]
    source = BY_NAME.format(**vars(named))
    result = run(tmp_path, source)
    assert result.outcome is Outcome.INVARIANT
    assert "doesn't see all that changes in" in result.why_every_order
    monkeypatch.setattr(NamedState, "changed", lambda self: "")
    assert run(tmp_path, source).outcome is Outcome.PASSED


@pytest.mark.parametrize("name", NAMED)
def test_what_only_a_name_reaches_is_put_back(name: str, tmp_path: Path):
    """The search of every order starts from what was there before the first step of the search that skipped some."""
    path = tmp_path / "model.py"
    path.write_text(f"{HEADER}\n{NAMED[name].helpers}\n")
    module = load_model(path).module
    kept = NamedState(load_model(path))
    module = kept.model.module
    assert kept.changed() == ""
    exec(NAMED[name].change, vars(module))  # noqa: S102 - the change the model above makes
    assert eval(NAMED[name].has_changed, vars(module))  # noqa: S307
    assert kept.changed()
    assert kept.put_back() == ""
    assert not eval(NAMED[name].has_changed, vars(module))  # noqa: S307
    assert kept.changed() == ""


def test_an_iterator_a_step_used_up_stops_the_check(tmp_path: Path):
    """Regression: the second search started with the iterator at its end, never saw the bug, and passed."""
    (tmp_path / "turns_app.py").write_text("turns = iter([1])\n")
    source = """
import turns_app as app


@tla.max_calls(1)
async def take() -> None:
    if next(app.turns, 0):
        await r.set("seen", "1")
"""
    with forgetting_imports(), pytest.raises(UnkeyableValueError, match="can't put back"):
        run(tmp_path, source)


def test_a_look_at_all_tasks_turns_skipping_off(tmp_path: Path):
    """A request that ends is gone from them, and the one that looks need not hold it."""
    source = """
is_under_way = False


@tla.max_calls(1)
async def first() -> None:
    global is_under_way
    is_under_way = True
    await r.get("x")


@tla.max_calls(1)
async def second() -> None:
    if is_under_way:
        await r.get("y")
        if len(asyncio.all_tasks()) == 2:
            await r.set("seen", "1")
"""
    assert run(tmp_path, source, skip_orders=False).outcome is Outcome.INVARIANT
    result = run(tmp_path, source)
    assert result.outcome is Outcome.INVARIANT


def test_a_class_that_says_how_to_copy_it_is_not_asked(tmp_path: Path):
    """Asking runs its code, which could change the state while the check reads it."""
    source = """
copies = 0


class Dice(random.Random):
    def __reduce__(self) -> tuple:
        global copies
        copies += 1
        return super().__reduce__()


@tla.max_calls(1)
async def hold() -> None:
    held = Dice(1)
    await r.get("x")
    if copies:
        await r.set("seen", "1")
"""
    assert run(tmp_path, source).outcome is Outcome.PASSED

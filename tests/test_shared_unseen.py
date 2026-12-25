"""Whatever two tasks can share, a step that changes it is told apart from one that looks at it.

A state's key can't show all of a Python value, and skipping orders relies on what it shows. So each kind of thing
below is shared by two tasks, one of which changes it while the other looks at it, and both things the second can
see must be found: that it had changed, and that it hadn't.
"""

from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.kinds import IMPORTS, KINDS, Kind
from tla_py import footprints
from tla_py.checker import check
from tla_py.model import load_model
from tla_py.named_state import NamedState
from tla_py.outside import forgetting_imports
from tla_py.task_keys import StateWalk
from tla_py.tasks import ReplayDivergedError, UnkeyableValueError
from tla_py.verdict import ModelBehaviorError, Outcome, Result

HEADER = f"""{IMPORTS}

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
    if kind.refused:
        with pytest.raises(UnkeyableValueError, match=kind.refused):
            run(tmp_path, source_of(kind, TWO_TASKS, seen=seen))
        return
    assert run(tmp_path, source_of(kind, TWO_TASKS, seen=seen)).outcome is Outcome.INVARIANT
    if kind.fits_module_state:
        assert run(tmp_path, source_of(kind, TWO_REQUESTS, seen=seen)).outcome is Outcome.INVARIANT


def test_without_who_holds_what_a_look_at_it_as_it_was_is_lost(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """The claim that a key shows every change to a thing, whoever holds it, is wrong for these."""
    monkeypatch.setattr(footprints.StepNote, "_changed_unseen", lambda *_: set())
    kinds = {name: kind for name, kind in KINDS.items() if kind.fits_module_state and not kind.refused}
    lost = {
        name
        for name, kind in kinds.items()
        if run(tmp_path, source_of(kind, TWO_REQUESTS, seen=False)).outcome is Outcome.PASSED
    }
    assert lost >= {"a list", "a queue", "an error's notes", "an error's number", "a lambda's attribute"}


# --------------------------------------------------------- a module variable

ONE_NAME = """
{made}
is_under_way = False


@tla.max_calls(1)
async def change() -> None:
    global is_under_way
    is_under_way = True
    await r.get("x")
    {change}
    await r.get("x")


@tla.max_calls(1)
async def look() -> None:
    if not is_under_way:
        return
    await r.get("y")
    has_changed = {has_changed}
    await r.get("y")
    if has_changed is {seen}:
        await r.set("seen", "1")
"""
# What only a call can make.
MADE_IN_A_CALL = ("await", "current_task", "get_running_loop", "name.set")
AT_THE_TOP = {name: kind for name, kind in KINDS.items() if not any(item in kind.make for item in MADE_IN_A_CALL)}


def answer(tmp_path: Path, kind: Kind, *, seen: bool, skip_orders: bool) -> str:
    """The outcome, or that the check stopped, for whatever reason."""
    made = kind.make.replace("; ", "\n")
    source = ONE_NAME.format(made=made, change=kind.change, has_changed=kind.has_changed, seen=seen)
    try:
        return run(tmp_path, f"{kind.helpers}\n{source}", skip_orders=skip_orders).outcome
    except (ModelBehaviorError, ReplayDivergedError, UnkeyableValueError, AssertionError):
        return "stopped"


@pytest.mark.parametrize("seen", [True, False], ids=["changed", "as it was"])
@pytest.mark.parametrize("kind", AT_THE_TOP.values(), ids=AT_THE_TOP.keys())
def test_a_change_to_a_module_variable_gets_the_same_answer(kind: Kind, seen: bool, tmp_path: Path):
    every = answer(tmp_path, kind, seen=seen, skip_orders=False)
    # The variables of a context can't be put back for a second search, and the message says so.
    fewer = "stopped" if kind is KINDS["a context"] else every
    assert answer(tmp_path, kind, seen=seen, skip_orders=True) == fewer


def test_a_queue_as_it_was_is_lost_without_its_open_work(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Regression: a queue's key left out how much of it is still to be done, so nothing seemed to change."""
    queue = KINDS["a queue's open work"]
    assert answer(tmp_path, queue, seen=False, skip_orders=True) == Outcome.INVARIANT
    monkeypatch.setattr(StateWalk, "beside_its_state", lambda *_: None)
    assert answer(tmp_path, queue, seen=False, skip_orders=True) == Outcome.PASSED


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
    "a dict that does more than hold": Named(
        "class Bag(dict):\n    def _fail(self, *_):\n        raise AssertionError('its code ran')\n\n"
        "    copy = clear = update = keys = values = items = __iter__ = __setitem__ = _fail\n\n\n"
        "class Kept:\n    bag = Bag(a=1)",
        "Kept.bag.pop('a', None)",
        "'a' not in Kept.bag",
        "Kept.bag.setdefault('a', 1)",
    ),
    "a frozen dataclass": Named(
        "@dataclasses.dataclass(frozen=True)\nclass Limits:\n    most: int = 0\n\n\nclass Kept:\n    limits = Limits()",
        "object.__setattr__(Kept.limits, 'most', 1)",
        "Kept.limits.most == 1",
        "object.__setattr__(Kept.limits, 'most', 0)",
    ),
    "where a file is read": Named(
        'class Kept:\n    file = io.StringIO("ab")', "Kept.file.read(1)", "Kept.file.tell()", "Kept.file.seek(0)"
    ),
    "an attribute of a partial": Named(
        "class Kept:\n    call = functools.partial(int)\n    call.seen = 0",
        "Kept.call.seen = 1",
        "Kept.call.seen == 1",
        "Kept.call.seen = 0",
    ),
    "the list of a bound method": Named(
        "class Kept:\n    add = [].append", "Kept.add(1)", "Kept.add.__self__", "Kept.add.__self__.clear()"
    ),
    "what a weak reference leads to": Named(
        "class Key:\n    n = 0\n\n\nkey = Key()\n\n\nclass Kept:\n    ref = weakref.ref(key)",
        "Kept.ref().n = 1",
        "Kept.ref().n == 1",
        "Kept.ref().n = 0",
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


ANYTHING = """
import logging
import types
from unittest import mock


# It says it is a dict, as a proxy for one does.
class Proxy:
    __class__ = property(lambda self: dict)


class Refusing(type):
    def __setattr__(cls, name, value):
        raise AttributeError(name)


class Closed(metaclass=Refusing):
    items = []


def _turns():
    yield 1


class Kept:
    proxy = Proxy()
    closed_class = Closed
    dice = random.SystemRandom()
    file = io.StringIO()
    ended, turning = _turns(), _turns()
    fake, log, local = mock.MagicMock(), logging.getLogger("a"), threading.local()
    lock, waiting, words = threading.Lock(), threading.Condition(), types.MappingProxyType({"a": []})
    dead = weakref.ref(set([1]))
    error = None
    nothing = {}, [], set(), collections.deque(), collections.OrderedDict(), collections.defaultdict(list)


Kept.file.close()
list(Kept.ended)
next(Kept.turning)
Kept.itself = Kept.nothing[1]
Kept.itself.append(Kept)
"""


def test_whatever_a_module_holds_can_be_watched(tmp_path: Path):
    """The search of every order takes this look too, before its first step, so it must run none of the code's own."""
    path = tmp_path / "model.py"
    path.write_text(f"{HEADER}\n{ANYTHING}\n")
    kept = NamedState(load_model(path))
    assert (kept.changed(), kept.put_back(), kept.unseen) == ("", "", "")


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


def test_a_context_a_step_changed_stops_the_check(tmp_path: Path):
    """Regression: the second search started with the variable set, so nobody saw it unset, and it passed."""
    source = """
class Kept:
    context = contextvars.copy_context()


@tla.max_calls(1)
async def change() -> None:
    Kept.context.run(name.set, "ana")


@tla.max_calls(1)
async def look() -> None:
    await r.get("y")
    if not Kept.context.run(name.get):
        await r.set("seen", "1")
"""
    with pytest.raises(UnkeyableValueError, match="can't put back"):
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

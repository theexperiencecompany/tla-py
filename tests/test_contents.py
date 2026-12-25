"""What a request holds is part of the state, all of it, or the check stops and names what it can't tell.

One request reads a key before or after another writes it, and only then changes the thing under test, or doesn't.
Later both ways stand at the same line, and differ in nothing but that thing. If the state left out the change, the
search would go on from one of them alone: each kind is checked with a rule that breaks in the one, and with a rule
that breaks in the other. The trace to the broken rule is then replayed, as a search that took two states for one can
give the way to the first and what follows from the second.
"""

from pathlib import Path

import pytest

from tests.kinds import IMPORTS, KINDS, Kind
from tla_py.checker import check
from tla_py.model import load_model
from tla_py.replay import replay
from tla_py.tasks import UnkeyableValueError
from tla_py.verdict import Outcome, Result

MODEL = """
{helpers}

{at_the_top}
writer = "idle"


@tla.max_calls(1)
async def write() -> None:
    global writer
    writer = "writing"
    await r.set("k", "1")
    writer = "done"


@tla.max_calls(1)
async def hold() -> None:
    if writer != "writing":
        return
    {make}
    if await r.get("k") is None:
        {change}
    await r.get("x")
    # At least one more read, the last of which is answered once the writer is done.
    while await r.get("k") is None or writer != "done":
        pass
    if ({has_changed}) is {seen}:
        await r.set("bad", "1")


def nothing_bad() -> bool:
    return tla.peek(r.get("bad")) is None
"""


def source_of(kind: Kind, *, seen: bool, is_module_state: bool = False) -> str:
    made = {"at_the_top": kind.make, "make": "pass"} if is_module_state else {"at_the_top": "", "make": kind.make}
    parts = {"helpers": kind.helpers, "change": kind.change, "has_changed": kind.has_changed}
    return IMPORTS + MODEL.format(**made, **parts, seen=seen)


def run(path: Path, *, skip_orders: bool) -> Result:
    settings = {"max_states": 2_000, "max_tasks": 2, "max_faults": 0, "max_clock_steps": 0, "skip_orders": skip_orders}
    # With crashes, a mistake in one of these models is an error of its own, not a request that ended early.
    return check(load_model(path), is_strict_throws=False, should_check_deadlock=False, crashes=True, **settings)


# No request holds these: they hang on the loop, which another test asks about.
HELD = {name: kind for name, kind in KINDS.items() if "all_tasks" not in kind.has_changed}


@pytest.mark.parametrize("skip_orders", [False, True], ids=["every order", "orders skipped"])
@pytest.mark.parametrize("seen", [True, False], ids=["changed", "as it was"])
@pytest.mark.parametrize("name", HELD)
def test_a_change_to_what_a_request_holds_is_part_of_the_state(
    name: str, seen: bool, skip_orders: bool, tmp_path: Path
):
    kind, path = HELD[name], tmp_path / "model.py"
    path.write_text(source_of(kind, seen=seen))
    if kind.refused:
        with pytest.raises(UnkeyableValueError, match=kind.refused):
            run(path, skip_orders=skip_orders)
        return
    _breaks_the_rule(path, skip_orders=skip_orders)


def _breaks_the_rule(path: Path, *, skip_orders: bool) -> None:
    found = run(path, skip_orders=skip_orders)
    assert found.outcome is Outcome.INVARIANT
    replayed = replay(load_model(path), found.replay, max_tasks=2, max_faults=0, max_clock_steps=0)
    assert replayed.outcome is Outcome.INVARIANT


OF_ASYNCIO = ("an event", "a queue", "a lock", "a semaphore", "an attribute of an event", "an attribute of a lock")


@pytest.mark.parametrize("skip_orders", [False, True], ids=["every order", "orders skipped"])
@pytest.mark.parametrize("seen", [True, False], ids=["changed", "as it was"])
@pytest.mark.parametrize("name", OF_ASYNCIO)
def test_a_change_to_a_lock_or_queue_of_the_module_is_part_of_the_state(
    name: str, seen: bool, skip_orders: bool, tmp_path: Path
):
    """Regression: the state shown for one left out its attributes, so a lock with an owner looked like one without."""
    path = tmp_path / "model.py"
    path.write_text(source_of(KINDS[name], seen=seen, is_module_state=True))
    _breaks_the_rule(path, skip_orders=skip_orders)


WHICH_LOCK = """
left, right = asyncio.Lock(), asyncio.Lock()
writer = "idle"


@tla.max_calls(1)
async def write() -> None:
    global writer
    writer = "writing"
    await r.set("k", "1")
    writer = "done"


@tla.max_calls(1)
async def hold() -> None:
    if writer != "writing":
        return
    async with left if await r.get("k") is None else right:
        async with right if left.locked() else left:
            await r.get("x")
            while await r.get("k") is None or writer != "done":
                pass
        if left.locked() is {seen}:
            await r.set("bad", "1")


def nothing_bad() -> bool:
    return tla.peek(r.get("bad")) is None
"""


@pytest.mark.parametrize("skip_orders", [False, True], ids=["every order", "orders skipped"])
@pytest.mark.parametrize("seen", [True, False])
def test_which_lock_a_request_releases_first_is_part_of_the_state(seen: bool, skip_orders: bool, tmp_path: Path):
    """Regression: two locks were held either way, and only async with knew which one it would release."""
    path = tmp_path / "model.py"
    path.write_text(IMPORTS + WHICH_LOCK.format(seen=seen))
    _breaks_the_rule(path, skip_orders=skip_orders)

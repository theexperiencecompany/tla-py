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


def source_of(kind: Kind, *, seen: bool) -> str:
    parts = {"helpers": kind.helpers, "make": kind.make, "change": kind.change, "has_changed": kind.has_changed}
    return IMPORTS + MODEL.format(**parts, seen=seen)


def run(path: Path) -> Result:
    settings = {"max_states": 2_000, "max_tasks": 2, "max_faults": 0, "max_clock_steps": 0}
    # With crashes, a mistake in one of these models is an error of its own, not a request that ended early.
    return check(load_model(path), is_strict_throws=False, should_check_deadlock=False, crashes=True, **settings)


# No request holds these: they hang on the loop, which another test asks about.
HELD = {name: kind for name, kind in KINDS.items() if "all_tasks" not in kind.has_changed}


@pytest.mark.parametrize("seen", [True, False], ids=["changed", "as it was"])
@pytest.mark.parametrize("name", HELD)
def test_a_change_to_what_a_request_holds_is_part_of_the_state(name: str, seen: bool, tmp_path: Path):
    kind, path = HELD[name], tmp_path / "model.py"
    path.write_text(source_of(kind, seen=seen))
    if kind.refused:
        with pytest.raises(UnkeyableValueError, match=kind.refused):
            run(path)
        return
    found = run(path)
    assert found.outcome is Outcome.INVARIANT
    replayed = replay(load_model(path), found.replay, max_tasks=2, max_faults=0, max_clock_steps=0)
    assert replayed.outcome is Outcome.INVARIANT

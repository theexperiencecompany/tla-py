"""Namedtuples and dict subclasses are values of their builtin type that keep their class: TLC agrees with Python."""

from pathlib import Path

import pytest

from tla_py.checker import check
from tla_py.crosscheck import find_differences
from tla_py.model import load_model
from tla_py.tlc import run_tlc
from tla_py.translate import TranslationError, translate
from tla_py.verdict import Outcome

SETTINGS = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 10_000}

NAMEDTUPLES = """
from collections import namedtuple
from typing import Literal, NamedTuple

Point = namedtuple("Point", "x y")


class Pair(NamedTuple):
    a: int
    b: int = 0


where = Point(0, 0)
pair = Pair(1)
seen = ""


def move(dx: Literal[0, 1]) -> None:
    global where, pair, seen
    x, y = where
    where = where._replace(x=(x + dx) % 3)
    pair = Pair(pair[0], pair.b + dx) if pair.b < 2 else pair
    parts = [
        repr(where),
        type(where[:1]).__name__,
        type(where + (1,)).__name__,
        str(where == (where.x, 0)),
        str(isinstance(pair, tuple) and isinstance(pair, Pair) and not isinstance(where, Pair)),
        str(len(pair)),
        str(where._asdict()),
        str(pair._fields),
    ]
    seen = "|".join(parts)


def far() -> bool:
    return where.x < 2 and pair[1] < 2
"""

NAMEDTUPLE_ERRORS = """
from collections import namedtuple
from typing import Literal

Point = namedtuple("Point", "x y")
where = Point(0, 1)
seen = ""


def poke(how: Literal[0, 1]) -> None:
    global seen
    try:
        if how == 0:
            where._replace(z=1)
        else:
            where.z
    except (ValueError, TypeError):
        seen = "value"
    except AttributeError:
        seen = "attribute"


def quiet() -> bool:
    return seen == ""
"""

DICT_SUBCLASS = """
from typing import Literal


class Tally(dict):
    def __missing__(self, key: str) -> int:
        return 0


counts = Tally()
seen = ""


def add(k: Literal["a", "b"]) -> None:
    global seen
    if counts[k] < 2:
        counts[k] = counts[k] + 1
    if counts["b"] < 1:
        counts["b"] += 1
    plain = counts.copy()
    found = isinstance(counts, Tally)
    seen = f"{type(plain).__name__} {counts.get('c')} {'c' in counts} {type(counts).__name__} {found}"


def small() -> bool:
    return counts["a"] < 2
"""

SHARED_FIELD = """
from typing import NamedTuple


class Box(NamedTuple):
    items: list[int]


box = Box([])


def fill() -> None:
    if len(box.items) < 2:
        box.items.append(1)


def short() -> bool:
    return len(box.items) < 2
"""


@pytest.mark.parametrize(
    ("source", "outcome"),
    [
        (NAMEDTUPLES, Outcome.INVARIANT),
        (NAMEDTUPLE_ERRORS, Outcome.INVARIANT),
        (DICT_SUBCLASS, Outcome.INVARIANT),
        (SHARED_FIELD, Outcome.INVARIANT),
    ],
    ids=["namedtuples", "namedtuple-errors", "dict-subclass", "shared-field"],
)
def test_value_classes_agree_with_python(source: str, outcome: Outcome, tmp_path: Path):
    path = tmp_path / "model.py"
    path.write_text(source)
    model = load_model(path)
    direct = check(model, **SETTINGS)
    tlc = run_tlc(model, translate(model, **SETTINGS), is_strict_throws=False, workdir=tmp_path / "tlc").result
    assert find_differences(model, direct, tlc) == []
    assert direct.outcome is tlc.outcome is outcome
    assert direct.trace[-1].state == tlc.trace[-1].state


def test_a_namedtuple_with_its_own_methods_is_refused(tmp_path: Path):
    path = tmp_path / "model.py"
    path.write_text(
        "from typing import NamedTuple\n\n\nclass P(NamedTuple):\n    a: int\n\n    def twice(self) -> int:\n"
        "        return 2 * self.a\n\n\nn = 0\n\n\ndef make() -> None:\n    global n\n    n = P(1)[0]\n"
    )
    with pytest.raises(TranslationError, match="P defines twice, which tla-py doesn't translate on a namedtuple"):
        translate(load_model(path), **SETTINGS)


ASYNC_TALLY = """
import asyncio
from typing import Literal


class Tally(dict):
    def __missing__(self, key: str) -> int:
        return 0


tally = Tally()


async def bump(k: Literal["a", "b"]) -> None:
    await asyncio.sleep(0)
    if tally[k] < 2:
        tally[k] += 1


def small() -> bool:
    return sum(tally.values()) < 4
"""


def test_a_dict_subclass_held_by_tasks_counts_its_contents(tmp_path: Path):
    """Regression: the async engine keyed a dict subclass by its attributes, so every tally was one state."""
    path = tmp_path / "model.py"
    path.write_text(ASYNC_TALLY)
    model = load_model(path)
    settings = {**SETTINGS, "max_tasks": 2}
    direct = check(model, **settings)
    tlc = run_tlc(model, translate(model, **settings), is_strict_throws=False, workdir=tmp_path / "tlc", max_tasks=2)
    assert find_differences(model, direct, tlc.result) == []
    assert direct.outcome is Outcome.INVARIANT

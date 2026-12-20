"""Lists, dicts and sets shared between names, objects and calls, changed in place: TLC agrees with Python."""

from pathlib import Path

import pytest

from tla_py.checker import check
from tla_py.crosscheck import find_differences
from tla_py.heap import SWITCH
from tla_py.model import load_model
from tla_py.tlc import run_tlc
from tla_py.translate import translate
from tla_py.verdict import Outcome

SETTINGS = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 10_000}

ALIASED_NAMES = """
items: list[int] = []
view = items


def add() -> None:
    if len(view) < 2:
        view.append(1)


def same_length() -> bool:
    return len(items) == len(view) and items is view
"""

PARAMETER_CHANGED = """
items: list[int] = []


def push(target: list[int], value: int) -> None:
    target.append(value)


def add() -> None:
    if len(items) < 2:
        push(items, len(items))


def short() -> bool:
    return len(items) < 2
"""

LOCAL_ROW = """
from typing import Literal

grid = [[0], [0]]


def grow(row: Literal[0, 1]) -> None:
    line = grid[row]
    if len(line) < 3:
        line.append(row)


def rows_short() -> bool:
    return all(len(line) < 3 for line in grid)
"""

SHARED_BY_OBJECTS = """
class Bag:
    def __init__(self, items: list[int]) -> None:
        self.items = items


shared: list[int] = []
first = Bag(shared)
second = Bag(shared)


def add() -> None:
    if len(first.items) < 2:
        first.items.append(1)


def both_see_it() -> bool:
    return len(second.items) == len(first.items) == len(shared)
"""

AUGMENTED = """
items: list[int] = []
view = items
seen = {1}
alias = seen


def extend() -> None:
    global view
    if len(items) < 2:
        view += [len(items)]


def grow_set() -> None:
    global alias
    alias |= {2}


def agree() -> bool:
    return items == view and 2 not in seen
"""

DICT_AND_SET = """
counts: dict[str, list[int]] = {}
keys: set[str] = set()


def record(name: str) -> None:
    bucket = counts.setdefault(name, [])
    if len(bucket) < 2:
        bucket.append(1)
    tags = keys
    tags.add(name)


def consistent() -> bool:
    return set(counts) == keys and all(len(bucket) <= 2 for bucket in counts.values())
"""

FOR_ROWS = """
grid = [[0], [1]]


def bump() -> None:
    for row in grid:
        if len(row) < 2:
            row.append(row[0])


def rows_short() -> bool:
    return all(len(row) <= 2 for row in grid)
"""


ITERATORS = """
tokens = [" ", "a", " ", "b"]
seen: list[str] = []


def _next_significant(stream):
    for token in stream:
        if token != " ":
            return token
    return None


def read() -> None:
    stream = iter(tokens)
    first = _next_significant(stream)
    second = _next_significant(stream)
    third = next(stream, None)
    if len(seen) < 2:
        seen.append(f"{first}{second}{third}")


def joined_in_order() -> bool:
    return all(entry == "abNone" for entry in seen)
"""

REMOVE_WHILE_ITERATING = """
items = [1, 2, 3]


def drop() -> None:
    for item in items:
        items.remove(item)


def emptied() -> bool:
    return items != [2]
"""

DICT_GROWS_IN_LOOP = """
table = {"a": 1}


def grow() -> None:
    for key in table:
        if len(table) < 2:
            table[key + "b"] = 0
"""

EXHAUSTED = """
items = [1]
got = 0


def take() -> None:
    global got
    stream = iter(items)
    got = next(stream)
    got = next(stream)
"""


@pytest.fixture
def heap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(SWITCH, "1")


@pytest.mark.parametrize(
    ("source", "outcome"),
    [
        (ALIASED_NAMES, Outcome.PASSED),
        (PARAMETER_CHANGED, Outcome.INVARIANT),
        (LOCAL_ROW, Outcome.INVARIANT),
        (SHARED_BY_OBJECTS, Outcome.PASSED),
        (AUGMENTED, Outcome.INVARIANT),
        (DICT_AND_SET, Outcome.PASSED),
        (FOR_ROWS, Outcome.PASSED),
        (ITERATORS, Outcome.PASSED),
        (REMOVE_WHILE_ITERATING, Outcome.INVARIANT),
        (DICT_GROWS_IN_LOOP, Outcome.EXCEPTION),
        (EXHAUSTED, Outcome.EXCEPTION),
    ],
    ids=[
        "aliased-names", "parameter", "local-row", "objects", "augmented", "dict-set", "for-rows",
        "iterators", "remove-while-iterating", "dict-grows-in-loop", "exhausted",
    ],  # fmt: skip
)
def test_shared_containers_agree_with_python(heap: None, source: str, outcome: Outcome, tmp_path: Path):
    path = tmp_path / "model.py"
    path.write_text(source)
    model = load_model(path)
    direct = check(model, **SETTINGS)
    tlc = run_tlc(model, translate(model, **SETTINGS), is_strict_throws=False, workdir=tmp_path / "tlc").result
    assert find_differences(direct, tlc) == []
    assert direct.outcome is outcome

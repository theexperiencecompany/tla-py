"""Lists, dicts and sets shared between names, objects and calls, changed in place: TLC agrees with Python."""

from pathlib import Path

import pytest

from tla_py.checker import check
from tla_py.crosscheck import find_differences
from tla_py.model import load_model
from tla_py.tlc import TranslationGapError, run_tlc
from tla_py.translate import TranslationError, translate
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
    return items == view and (2 in seen) == (2 in alias)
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


# Once refused, as the translation copied containers: a class given the caller's list, a container
# read into a name before it changes, a shared list stored inside a new one, a helper that changes its parameter.
CALLERS_LIST = """
class Bag:
    def __init__(self, items: list[int]) -> None:
        self.items = items


bag = Bag([])


def add() -> None:
    if len(bag.items) < 2:
        bag.items.append(1)
"""

ESCAPED = """
class Box:
    def __init__(self) -> None:
        self.items = []


box = Box()
seen = 0


def step() -> None:
    global seen
    alias = box.items
    if len(alias) < 2:
        box.items.append(1)
        seen = len(alias)


def seen_every_append() -> bool:
    return seen == len(box.items)
"""

NESTED_SHARED = """
class Box:
    def __init__(self) -> None:
        self.rows = [[]]


box = Box()
shared: list[int] = []


def share() -> None:
    if not box.rows[0]:
        box.rows = [shared]


def grow() -> None:
    if len(box.rows[0]) < 1:
        box.rows[0].append(1)


def shared_stays_empty() -> bool:
    return not shared
"""

HELPER_PARAMETER = """
items = []


def _add(target: list, value: int) -> None:
    target.append(value)


def push() -> None:
    if len(items) < 2:
        _add(items, 1)


def at_most_one() -> bool:
    return len(items) <= 1
"""

CHAINED = """
root: list[list[int]] = []
done = False


def build() -> None:
    global root, done
    if done:
        return
    top = tokens = []
    inner = []
    tokens.append(inner)
    tokens = inner
    tokens.append(1)
    root = top
    done = True


def nested_once() -> bool:
    return root != [[1]]
"""

# rows[i].append(_bump()) appends to the row rows[i] named before _bump() changed i, as Python does.
ROW_BEFORE_ARGUMENT = """
i = 0
rows = [[], []]


def _bump() -> int:
    global i
    i = 1
    return 7


def step() -> None:
    if not rows[0]:
        rows[i].append(_bump())


def second_row_empty() -> bool:
    return not rows[1]
"""

BOUND_METHODS = """
parts: list[str] = []


def _emit_all(write, words):
    for word in words:
        write(word)


def _shout(word: str) -> str:
    return word.upper()


def emit() -> None:
    if len(parts) < 2:
        write = parts.append
        _emit_all(write, ["a"])
        transform = _shout
        parts.append(transform("b"))


def not_both() -> bool:
    return "".join(parts) != "aB"
"""


REPEATED_ITEM = """
made = 0


def build() -> None:
    global made
    rows = [[]] * 3
    rows[2].append(5)
    made = len(rows[0])


def one_list_three_times() -> bool:
    return made in (0, 1)
"""

LAMBDA_VALUES = """
from typing import Literal

total = 0


def _apply(fn, value: int) -> int:
    return fn(value)


def step(v: Literal[0, 1]) -> None:
    global total
    double = lambda x: x * 2
    offset = 1
    shift = lambda x: x + offset
    total = (_apply(double, v) + shift(total)) % 5


def small() -> bool:
    return total < 4
"""

LAMBDA_SHARES_CAPTURED_LIST = """
log: list[int] = []


def add() -> None:
    sink = log
    record = lambda value: sink.append(value)
    if len(log) < 2:
        record(len(log))


def short() -> bool:
    return len(log) < 2
"""


GET_DEFAULT_SHARED = """
from typing import Literal

items: list[int] = []
table: dict[str, list[int]] = {}


def _pick(key: str) -> list[int]:
    return table.get(key, items)


def add(k: Literal["a", "b"]) -> None:
    found = _pick(k)
    if len(found) < 2:
        found.append(1)


def items_short() -> bool:
    return len(items) < 2
"""


DICT_COPY_SHARES = """
from typing import Literal

table: dict[str, list[int]] = {"a": []}


def add(key: Literal["a"]) -> None:
    copy = dict(table)
    if len(copy[key]) < 2:
        copy[key].append(1)


def short() -> bool:
    return len(table["a"]) < 2
"""


@pytest.mark.parametrize(
    ("source", "outcome"),
    [
        (ALIASED_NAMES, Outcome.PASSED),
        (PARAMETER_CHANGED, Outcome.INVARIANT),
        (LOCAL_ROW, Outcome.INVARIANT),
        (SHARED_BY_OBJECTS, Outcome.PASSED),
        (AUGMENTED, Outcome.PASSED),
        (DICT_AND_SET, Outcome.PASSED),
        (FOR_ROWS, Outcome.PASSED),
        (ITERATORS, Outcome.PASSED),
        (REMOVE_WHILE_ITERATING, Outcome.INVARIANT),
        (DICT_GROWS_IN_LOOP, Outcome.EXCEPTION),
        (EXHAUSTED, Outcome.EXCEPTION),
        (BOUND_METHODS, Outcome.INVARIANT),
        (CALLERS_LIST, Outcome.PASSED),
        (ESCAPED, Outcome.PASSED),
        (NESTED_SHARED, Outcome.INVARIANT),
        (HELPER_PARAMETER, Outcome.INVARIANT),
        (CHAINED, Outcome.INVARIANT),
        (ROW_BEFORE_ARGUMENT, Outcome.PASSED),
        (REPEATED_ITEM, Outcome.PASSED),
        (LAMBDA_VALUES, Outcome.INVARIANT),
        (LAMBDA_SHARES_CAPTURED_LIST, Outcome.INVARIANT),
        (GET_DEFAULT_SHARED, Outcome.INVARIANT),
        (DICT_COPY_SHARES, Outcome.INVARIANT),
    ],
    ids=[
        "aliased-names",
        "parameter",
        "local-row",
        "objects",
        "augmented",
        "dict-set",
        "for-rows",
        "iterators",
        "remove-while-iterating",
        "dict-grows-in-loop",
        "exhausted",
        "bound-methods",
        "callers-list",
        "escaped",
        "nested-shared",
        "helper-parameter",
        "chained",
        "row-before-argument",
        "repeated-item",
        "lambda-values",
        "lambda-shares-captured-list",
        "get-default-shared",
        "dict-copy-shares",
    ],
)
def test_shared_containers_agree_with_python(source: str, outcome: Outcome, tmp_path: Path):
    path = tmp_path / "model.py"
    path.write_text(source)
    model = load_model(path)
    direct = check(model, **SETTINGS)
    tlc = run_tlc(model, translate(model, **SETTINGS), is_strict_throws=False, workdir=tmp_path / "tlc").result
    assert find_differences(model, direct, tlc) == []
    assert direct.outcome is outcome


LATE_BINDING = {
    "rebound": "n = 0\n\ndef f() -> None:\n    global n\n    k = 1\n    g = lambda: k\n    k = 2\n    n = g()\n",
    "loop": "n = 0\n\ndef f() -> None:\n    global n\n    for k in [1, 2]:\n        g = lambda: k\n    n = g()\n",
}


@pytest.mark.parametrize("name", sorted(LATE_BINDING))
def test_a_lambda_over_a_name_bound_again_is_refused(name: str, tmp_path: Path):
    """A closure reads the name when it is called, so capturing its value when the lambda is made is wrong."""
    path = tmp_path / "model.py"
    path.write_text(LATE_BINDING[name])
    with pytest.raises(TranslationError, match="only when nothing binds k again"):
        translate(load_model(path), **SETTINGS)


def test_library_code_with_a_refused_lambda_stops_only_where_it_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Regression: a lambda tla-py refuses, in library code a model never runs, failed the whole translation."""
    (tmp_path / "helper_late.py").write_text(
        "def pick(n: int) -> int:\n    if n > 5:\n        k = 1\n        g = lambda: k\n        k = 2\n"
        "        return g()\n"
        "    return n + 1\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    path = tmp_path / "model.py"
    path.write_text(
        "from typing import Literal\n\nfrom helper_late import pick\n\nn = 0\n\n\ndef step(v: Literal[0, 1]) -> None:\n"
        "    global n\n    n = pick(v)\n\n\ndef small() -> bool:\n    return n < 2\n"
    )
    model = load_model(path)
    direct = check(model, **SETTINGS)
    tlc = run_tlc(model, translate(model, **SETTINGS), is_strict_throws=False, workdir=tmp_path / "tlc").result
    assert find_differences(model, direct, tlc) == []
    assert direct.outcome is tlc.outcome is Outcome.INVARIANT


def test_a_list_inside_itself_stops_the_check_instead_of_hanging_tlc(tmp_path: Path):
    path = tmp_path / "cycle.py"
    path.write_text(
        "items: list[object] = []\nn = 0\n\ndef make_cycle() -> None:\n    global n\n    if not items:\n"
        "        items.append(items)\n    n = len(items)\n"
    )
    model = load_model(path)
    with pytest.raises(TranslationGapError, match="contains itself"):
        run_tlc(model, translate(model, **SETTINGS), is_strict_throws=False, workdir=tmp_path / "tlc")

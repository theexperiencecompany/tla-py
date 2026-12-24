"""What tla-py works out about a parameter no type hint describes."""

import contextlib
import os
from pathlib import Path

import pytest

from tla_py.checker import check
from tla_py.model import Model, load_model
from tla_py.translate import TranslationError, translate
from tla_py.trials import GuessRefusedError
from tla_py.verdict import Outcome

SOURCE = '''
import os
from typing import Any

LEVELS = {"low": 1, "high": 2}


class Request:
    def __init__(self, path: str) -> None:
        self.path = path
        self.method = "GET"


def helper(name: str) -> str:
    return name


def route(request):
    return request.path.split("/") if request.method == "GET" else None


def total(rows):
    return sum(row["price"] * 2 for row in rows if row["name"].strip())


def passes(thing):
    same = thing
    return helper(same)


def checked(value):
    if isinstance(value, bytes):
        return value


def counts(number):
    return number // 2 + 1


def sphinx(size, kind):
    """Do.

    :param int size: How many.
    :type kind: str or None
    """


def google(sizes, mode):
    """Do.

    Args:
        sizes (list of bool): Which.
        mode ({'r', 'w'}, optional): How.
    """


def numpy(flag, other):
    """Do.

    Parameters
    ----------
    flag, other : bool
        Whether.
    """


def anything(words: Any, items: list):
    words.upper()
    for item in items:
        item + 1


def nothing(where):
    os.fspath(where)
'''


@pytest.fixture(scope="module")
def model(tmp_path_factory) -> Model:
    path = tmp_path_factory.mktemp("evidence") / "guessed.py"
    path.write_text(SOURCE)
    return load_model(path)


def types_tried(model: Model, name: str) -> list[set[str]]:
    (action,) = (action for action in model.actions if action.name == name)
    return [{type(value).__name__ for value in domain} for domain in action.domains]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("route", [{"Request"}]),
        ("total", [{"list"}]),
        ("passes", [{"str"}]),
        ("checked", [{"bytes"}]),
        ("counts", [{"int", "float"}]),
        ("sphinx", [{"int"}, {"str", "NoneType"}]),
        ("google", [{"list"}, {"str"}]),
        ("numpy", [{"bool"}, {"bool"}]),
        ("anything", [{"str"}, {"list"}]),
    ],
)
def test_the_code_says_what_a_parameter_takes(model: Model, name: str, expected: list[set[str]]):
    assert types_tried(model, name) == expected


def test_a_dictionary_gets_the_keys_the_code_reads(model: Model):
    (action,) = (action for action in model.actions if action.name == "total")
    rows = [row for (value,) in action.argument_lists for row in value]
    assert {key for row in rows for key in row} == {"price", "name"}


def test_the_choices_a_docstring_names_are_the_ones_tried(model: Model):
    (action,) = (action for action in model.actions if action.name == "google")
    assert set(action.domains[1]) == {"r", "w"}


def values_tried(tmp_path: Path, source: str) -> set[object]:
    path = tmp_path / "tells.py"
    path.write_text(source)
    (action,) = load_model(path).actions
    return set(action.domains[0])


TELLS = """
import re

LEVELS = {'low': 1, 'high': 2}
SIZE = re.compile('[0-9]px')

def _inner(mode):
    return mode == 'deep'

def run(mode: str, other: bool) -> None:
    """


@pytest.mark.parametrize(
    ("code", "value"),
    [
        ("mode == 'fast'", "fast"),
        ("mode in ('r', 'w')", "w"),
        ("mode in LEVELS", "high"),
        ("mode.startswith('x-')", "x-a"),
        ("mode.split(',')", "a,b"),
        ("'=' in mode", "a=b"),
        ("re.match(r'v[0-9]+', mode)", "v0"),
        ("SIZE.match(mode)", "0px"),
        ("_inner(mode)", "deep"),
    ],
)
def test_the_values_the_code_tells_apart_are_tried(tmp_path: Path, code: str, value: str):
    assert value in values_tried(tmp_path, f"{TELLS}{code}\n")


def test_both_sides_of_a_bound_are_tried_within_the_hint_s_own(tmp_path: Path):
    source = "from typing import Annotated\nfrom annotated_types import Le\n\n"
    source += "def run(size: Annotated[int, Le(100)]) -> None:\n    size > 100 or size < 50\n"
    tried = values_tried(tmp_path, source)
    assert {49, 50, 51, 99, 100} <= tried
    assert 101 not in tried


def test_what_was_worked_out_is_said(model: Model):
    assert model.notes["route"] == ("request takes Request, going by how the code uses it",)


def tried(tmp_path: Path, source: str) -> Model:
    path = tmp_path / "trials.py"
    path.write_text(source)
    return load_model(path)


LEARNS = """
import json
import operator

class Reply:
    def __init__(self) -> None:
        self.status = 200

def _hidden(name):
    return operator.attrgetter(name)

def lacks_an_attribute(reply):
    return _hidden("status")(reply)

def lacks_a_key(row):
    return operator.itemgetter("id")(row) and row.items()

def wrong_type(size):
    return operator.lshift(size, 2)

def always_fails(thing):
    return [][3] if thing is not None else [][4]
"""


@pytest.mark.parametrize(
    ("name", "expected"), [("lacks_an_attribute", "Reply"), ("lacks_a_key", "dict"), ("wrong_type", "int")]
)
def test_how_a_call_fails_corrects_the_guess(tmp_path: Path, name: str, expected: str):
    assert types_tried(tried(tmp_path, LEARNS), name) == [{expected}]


def test_a_key_the_code_can_not_do_without_is_always_there(tmp_path: Path):
    model = tried(tmp_path, LEARNS)
    (action,) = (action for action in model.actions if action.name == "lacks_a_key")
    assert all("id" in row for (row,) in action.argument_lists)


def test_a_function_no_guess_suits_is_left_out_with_the_reason(tmp_path: Path):
    model = tried(tmp_path, LEARNS)
    assert "always_fails" not in {action.name for action in model.actions}
    reason = dict(model.skipped)["always_fails"]
    assert reason == "the inputs tla-py worked out for it end in IndexError: list index out of range"


def test_a_guess_never_reaches_outside(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    source = "import os\n\ndef write(name):\n    open(name.strip() or 'made', 'w')\n\n"
    source += "def sometimes(name, really=False):\n    if name == 'b' and really:\n        os.mkdir('made')\n"
    model = tried(tmp_path, source)
    assert dict(model.skipped)["write"] == "it writes a file"
    for action in model.actions:
        for arguments in action.argument_lists:
            with contextlib.suppress(GuessRefusedError):
                action.call(arguments)
    assert not (tmp_path / "made").exists()


def test_a_type_only_a_checker_imports_is_the_type(tmp_path: Path):
    (tmp_path / "shapes.py").write_text(
        "class Shape:\n    def __init__(self, sides: bool) -> None:\n        self.sides = sides\n"
    )
    path = tmp_path / "draws.py"
    path.write_text(
        "from __future__ import annotations\nfrom typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n"
        "    from shapes import Shape\n\ndef draw(shape: Shape) -> None: ...\n"
    )
    assert types_tried(load_model(path), "draw") == [{"Shape"}]


CLOSES = """
import os

def reads(path):
    with open(path) as file:
        return file.read()

def closes(number):
    os.close(number + 0)
"""


def test_a_guess_never_closes_the_program_s_own_files(tmp_path: Path):
    before = [os.fstat(number).st_ino for number in range(3)]
    model = tried(tmp_path, CLOSES)
    for action in model.actions:
        for arguments in action.argument_lists:
            with contextlib.suppress(GuessRefusedError, OSError, TypeError):
                action.call(arguments)
    assert [os.fstat(number).st_ino for number in range(3)] == before


ODD = """
import threading

class Refuses:
    def __deepcopy__(self, memo):
        raise RuntimeError("not this one")

class Locked:
    def __init__(self) -> None:
        self.lock = threading.Lock()

    def ping(self) -> None: ...

class Slotted(Exception):
    __slots__ = ("code",)

schema = Refuses()
count = 0

def takes_odd(odd: Refuses) -> None: ...

def pings(locked):
    locked.ping()

def fine(by: bool) -> None:
    global count
    count = min(count + by, 2)
"""


def test_an_odd_value_type_or_function_costs_only_itself(tmp_path: Path):
    model = tried(tmp_path, ODD)
    assert {action.name for action in model.actions} == {"fine", "pings", "takes_odd"}
    assert dict(model.untracked) == {"schema": "copying it raised RuntimeError: not this one"}
    assert model.skipped == ()


def test_a_class_built_on_type_is_looked_at_like_any_other(tmp_path: Path):
    source = "class Meta(type):\n    pass\n\nclass Reply(metaclass=Meta):\n    def __init__(self) -> None:\n"
    source += "        self.status = 200\n\ndef read(reply):\n    return reply.status\n"
    assert types_tried(tried(tmp_path, source), "read") == [{"Reply"}]


def test_a_package_s_own_file_is_the_package(tmp_path: Path):
    package = tmp_path / "shop"
    package.mkdir()
    (package / "__init__.py").write_text(
        "from shop.till import VAT\n\ndef price(net: bool) -> int:\n    return net + VAT\n"
    )
    (package / "till.py").write_text("VAT = 1\n")
    model = load_model(package / "__init__.py")
    assert (model.module.__name__, [action.name for action in model.actions]) == ("shop", ["price"])


MADE_AGAIN = """
import threading

class Pool:
    def __init__(self, size: bool) -> None:
        self.lock = threading.Lock()
        self.size = size
        self.taken = 0

class Holder:
    def __init__(self, pool: Pool) -> None:
        self.pool = pool

most = 0

def take(pool: Pool) -> None:
    global most
    with pool.lock:
        pool.taken += 1
        most = max(most, pool.taken)

def through(holder: Holder) -> None:
    take(holder.pool)

def at_most_one() -> bool:
    return most <= 1
"""


def test_an_object_that_can_not_be_copied_is_made_again_for_each_call(tmp_path: Path):
    model = tried(tmp_path, MADE_AGAIN)
    assert {action.name for action in model.actions} == {"take", "through"}
    result = check(model, is_strict_throws=False, should_check_deadlock=False, max_states=100)
    assert (result.outcome, result.distinct) == (Outcome.PASSED, 2)
    (take,) = (action for action in model.actions if action.name == "take")
    labels = [take.label(arguments) for arguments in take.argument_lists]
    assert labels == ["take(Pool(size=False))", "take(Pool(size=True))"]


def test_tlc_declines_an_object_that_can_not_be_copied(tmp_path: Path):
    source = (
        MADE_AGAIN.split("most = 0")[0] + "most = 0\n\ndef sees(pool: Pool) -> None:\n    global most\n    most = 1\n"
    )
    with pytest.raises(TranslationError, match="Pool can't be copied"):
        translate(tried(tmp_path, source), is_strict_throws=False, should_check_deadlock=False, max_states=10)


THROUGH = """
def run(text: str) -> None:
    {code}
"""


@pytest.mark.parametrize(
    ("code", "value"),
    [
        ("word = text.strip().lower()\n    word == 'yes'", "yes"),
        ("text.split(',')[0] == 'first'", "first"),
        ("int(text) == 404", "404"),
        ("text.encode() == b'raw'", "raw"),
        ("[c for c in text if c == ')']", ")"),
        ("len(text) > 40", "a" * 41),
        ("size = len(text)\n    size == 7", "a" * 7),
        ("name, _, rest = text.partition(':')\n    rest == 'tail'", "tail"),
    ],
)
def test_a_value_is_followed_through_what_is_computed_from_it(tmp_path: Path, code: str, value: str):
    assert value in values_tried(tmp_path, THROUGH.format(code=code))


def test_a_list_gets_the_lengths_the_code_tells_apart(tmp_path: Path):
    source = "def run(rows: list[bool]) -> None:\n    if len(rows) > 5:\n        rows.clear()\n"
    path = tmp_path / "lengths.py"
    path.write_text(source)
    (action,) = load_model(path).actions
    assert {4, 5, 6} <= {len(rows) for (rows,) in action.argument_lists}


def test_a_hint_s_own_values_are_the_only_ones(tmp_path: Path):
    source = "from typing import Literal\n\ndef run(mode: Literal['ok'] | None) -> None:\n    mode == 'bad'\n"
    assert values_tried(tmp_path, source) == {"ok", None}


NEVER = """
from typing import Never

def run(value, impossible: Never) -> None:
    value.strip()

def fine(by: bool) -> None: ...
"""


def test_a_parameter_without_values_costs_only_its_function(tmp_path: Path):
    model = tried(tmp_path, NEVER)
    assert [action.name for action in model.actions] == ["fine"]
    assert "run" in dict(model.skipped)


COPIES_BADLY = """
class Record:
    def __deepcopy__(self, memo):
        open("made", "w").close()
        return self

def run(record: Record, text) -> None:
    text.strip()
"""


def test_copying_an_input_reaches_nothing_outside(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    tried(tmp_path, COPIES_BADLY)
    assert not (tmp_path / "made").exists()

"""What tla-py works out about a parameter no type hint describes."""

from pathlib import Path

import pytest

from tla_py.model import Model, load_model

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


def test_what_nothing_describes_is_left_out_and_what_was_worked_out_is_said(model: Model):
    assert dict(model.skipped) == {
        "nothing": "its parameter where has no type hint, and nothing else says what it takes"
    }
    assert model.notes["route"] == ("request takes Request, going by how the code uses it",)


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

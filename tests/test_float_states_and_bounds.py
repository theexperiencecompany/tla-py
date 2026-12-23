"""Floats as state and as bounded parameters (issue #59)."""

from pathlib import Path
from typing import Annotated, Literal

import pytest
from annotated_types import Gt, Lt
from pydantic import Field

from tla_py.checker import check
from tla_py.domains import UnlistableTypeError, list_values
from tla_py.fingerprint import fingerprint
from tla_py.model import load_model
from tla_py.verdict import Outcome

SETTINGS = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 50}


def outcome(tmp_path: Path, source: str) -> tuple[Outcome, int]:
    path = tmp_path / "floats.py"
    path.write_text(source)
    result = check(load_model(path), **SETTINGS)
    return result.outcome, result.distinct


def test_minus_zero_is_a_state_of_its_own(tmp_path: Path):
    source = """
x: float = 0.0
step = 0

def flip() -> None:
    global x
    x = -0.0

def check_sign() -> None:
    global step
    if str(x) == "-0.0":
        step = 1

def never_triggered() -> bool:
    return step == 0
"""
    assert outcome(tmp_path, source)[0] is Outcome.INVARIANT


def test_nan_is_one_state(tmp_path: Path):
    source = "x: float = 0.0\n\ndef make_nan() -> None:\n    global x\n    x = float('nan')\n"
    assert outcome(tmp_path, source) == (Outcome.PASSED, 2)
    assert fingerprint([float("nan")]) == fingerprint([float("nan")])


def test_both_zeros_are_tried():
    assert [repr(value) for value in list_values(float | Literal["-0"])].count("0.0") == 1
    assert fingerprint(0.0) != fingerprint(-0.0)


@pytest.mark.parametrize("hint", [Annotated[float, Field(gt=0.0, lt=0.5)], Annotated[float, Gt(0.0), Lt(0.5)]])
def test_a_narrow_float_range_lists_values_inside_it(hint: object):
    values = list_values(hint)
    assert values
    assert all(0.0 < value < 0.5 for value in values)


def test_a_field_constraint_inside_annotated_bounds_an_int():
    assert list_values(Annotated[int, Field(ge=1, le=2)]) == [1, 2]


def test_multiples_follow_pydantic():
    assert {0.5, 1.0} <= set(list_values(Annotated[float, Field(multiple_of=0.1)]))
    with pytest.raises(UnlistableTypeError):
        list_values(Annotated[int, Field(multiple_of=0)])


class Price(float):
    def __repr__(self) -> str:
        return "Price"


def test_a_float_subclass_with_its_own_repr_keeps_its_value():
    assert fingerprint(Price(0)) != fingerprint(Price(1))
    assert fingerprint(Price(1)) == fingerprint(Price(1))
    assert fingerprint(Price("nan")) == fingerprint(Price("nan"))
    assert fingerprint(Price(-0.0)) != fingerprint(Price(0.0))


class Amount(float):
    def __new__(cls, value: float, unit: str) -> "Amount":
        made = super().__new__(cls, value)
        made.unit = unit
        return made


class Tagged(list):
    pass


def test_what_a_subclass_adds_to_a_built_in_value_is_part_of_the_state():
    assert fingerprint(Amount(1, "USD")) != fingerprint(Amount(1, "EUR"))
    assert fingerprint(Amount(1, "USD")) == fingerprint(Amount(1, "USD"))
    first, second = Tagged([1]), Tagged([1])
    second.tag = "x"
    assert fingerprint(first) != fingerprint(second)

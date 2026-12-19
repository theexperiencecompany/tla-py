"""TLC's printed values read into Python and print back as the same TLA+."""

import enum

import pytest

from tla_py import Function, ModelValue, format_value, parse_value
from tla_py.tla_values import TlaValueError, read_state


@pytest.mark.parametrize(
    "text",
    [
        "0",
        "-3",
        "TRUE",
        '"a \\"quoted\\" word"',
        "<<1, <<>>, {}>>",
        '[count |-> 1, name |-> "x"]',
        '(1 :> "a" @@ 2 :> "b")',
        "{p1, p2}",
        "{[a |-> 1], [a |-> 2]}",
    ],
)
def test_a_value_tlc_prints_reads_and_prints_back(text: str):
    assert parse_value(format_value(parse_value(text))) == parse_value(text)


def test_values_read_as_python_types():
    assert parse_value("<<1, 2>>") == (1, 2)
    assert parse_value("{p1}") == frozenset({ModelValue("p1")})
    assert parse_value("[a |-> TRUE]") == {"a": True}
    assert parse_value("1..3") == frozenset({1, 2, 3})
    assert isinstance(parse_value("{[a |-> 1]}"), frozenset)


def test_a_state_reads_one_or_many_variables():
    assert read_state("count = 3") == {"count": 3}
    assert read_state('/\\ x = 1\n/\\ y = <<"a">>') == {"x": 1, "y": ("a",)}


def test_python_state_prints_as_tla():
    class Color(enum.Enum):
        RED = 1

    assert format_value({"alice": None, "bob": [1, True]}) == "[alice |-> None, bob |-> <<1, TRUE>>]"
    assert format_value({3, 1, 2}) == "{1, 2, 3}"
    assert format_value({1: "x"}) == '(1 :> "x")'
    assert format_value(Color.RED) == "Color.RED"
    assert format_value(Function({"a": 1})) == "[a |-> 1]"


def test_values_without_a_tla_form_fail_loud():
    with pytest.raises(TlaValueError, match="float has no TLA"):
        format_value(1.5)
    with pytest.raises(TlaValueError):
        parse_value("<<1, 2")
    with pytest.raises(TlaValueError, match="after a value"):
        parse_value("1 2")

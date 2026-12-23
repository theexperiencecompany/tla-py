"""A str or int Enum member is a str or an int in TLA+ too, and keeps which member it is (issue #59)."""

import enum
from pathlib import Path

import pytest

from tla_py.checker import check
from tla_py.crosscheck import find_differences
from tla_py.encode import to_tla
from tla_py.errors import TranslationError
from tla_py.model import load_model
from tla_py.tlc import run_tlc
from tla_py.translate import translate

SETTINGS = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 10_000}
HEADER = """
from enum import Enum, IntEnum, StrEnum

class S(StrEnum):
    RED = "red"
    BLUE = "blue"

class I(IntEnum):
    LOW = 1
    HIGH = 2

class M(str, Enum):
    A = "a"
    B = "b"

"""
# Each group is one model: every expression's value, for every member, must be Python's.
GROUPS = {
    "identity": [
        "isinstance(s, S)",
        "isinstance(s, str)",
        "isinstance(i, I)",
        "isinstance(i, int)",
        "s is S.RED",
        "s == S.RED",
        "s == 'red'",
        "'red' == s",
        "m == 'a'",
        "i == 1",
        "s != 'red'",
        "type(s).__name__",
    ],
    "names": ["s.name", "s.value", "i.name", "i.value", "m.name", "m.value"],
    "text": [
        "repr(s)",
        "repr(i)",
        "repr(m)",
        "str(s)",
        "str(i)",
        "str(m)",
        "f'{s}'",
        "f'{i}'",
        "f'{m}'",
        "f'{s!r}'",
        "f'{s:>6}'",
        "f'{m:>6}'",
        "f'{i:03d}'",
    ],
    "strings": [
        "s + 'x'",
        "'x' + s",
        "s * 2",
        "len(s)",
        "s[0]",
        "s[1:]",
        "s[:]",
        "list(s)",
        "'r' in s",
        "s.upper()",
        "s.lower()",
        "s.strip()",
        "s.replace('r', 'R')",
        "s.startswith('r')",
        "'-'.join([s, m])",
        "s.join(['a', 'b'])",
    ],
    "numbers": [
        "i + 1",
        "1 + i",
        "i + I.HIGH",
        "i * 2",
        "-i",
        "abs(i)",
        "i % 2",
        "i // 2",
        "i / 2",
        "i & 1",
        "i ** 2",
        "i < I.HIGH",
        "max(i, 1)",
        "sum([i, i])",
        "int(i)",
        "round(i)",
        "[1, 2, 3][i]",
        "list(range(i))",
    ],
    "containers": [
        "[s, i]",
        "{s: 1}.get('red')",
        "{'red': 1}.get(s)",
        "{i: 1}.get(1)",
        "s in {'red'}",
        "sorted([s, 'a'])",
        "bool(s)",
        "not i",
        "{'k': s}",
    ],
}


@pytest.mark.parametrize("group", GROUPS)
def test_every_operation_gives_the_value_python_gives(group: str, tmp_path: Path):
    source = HEADER + "out: object = None\n\ndef act(s: S, i: I, m: M) -> None:\n    global out\n"
    source += f"    out = [{', '.join(GROUPS[group])}]\n"
    path = tmp_path / f"members_{group}.py"
    path.write_text(source)
    model = load_model(path)
    tlc = run_tlc(model, translate(model, **SETTINGS), is_strict_throws=False, workdir=tmp_path / "tlc").result
    assert find_differences(model, check(model, **SETTINGS), tlc) == []


def test_a_member_whose_class_changes_an_operator_is_refused():
    class Loud(enum.StrEnum):
        A = "a"

        def __len__(self) -> int:
            return 99

    with pytest.raises(TranslationError, match="__len__"):
        to_tla(Loud.A)


def test_a_flag_is_refused():
    class Permission(enum.IntFlag):
        READ = 1
        WRITE = 2

    with pytest.raises(TranslationError, match="Flag"):
        to_tla(Permission.READ | Permission.WRITE)

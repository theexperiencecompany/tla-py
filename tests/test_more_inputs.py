"""Values for the types real code names: paths, streams, callbacks, built-in bases and objects that can be called."""

import collections.abc
import datetime
import decimal
import io
import os
import pathlib
import re
import typing

import pytest

from tla_py.domains import list_values
from tla_py.fingerprint import fingerprint


class Writes(typing.Protocol):
    def write(self, data: bytes) -> object: ...


class Shift(datetime.tzinfo):
    def __init__(self, hours: bool) -> None:
        self.hours = hours


class Folded(str):
    pass


class Shape:
    pass


@pytest.mark.parametrize(
    ("hint", "kind"),
    [
        (os.PathLike, pathlib.PurePath),
        (os.PathLike[str], pathlib.PurePath),
        (pathlib.Path, pathlib.Path),
        (typing.IO[bytes], io.BytesIO),
        (typing.BinaryIO, io.BytesIO),
        (typing.TextIO, io.StringIO),
        (Writes, io.BytesIO),
        (bytearray, bytearray),
        (re.Pattern[str], re.Pattern),
        (datetime.timedelta, datetime.timedelta),
        (datetime.time, datetime.time),
        (decimal.Decimal, decimal.Decimal),
        (Shift, Shift),
        (Folded, Folded),
        (type, type),
    ],
)
def test_a_type_real_code_names_has_values(hint: object, kind: type):
    values = list_values(hint)
    assert values
    assert all(isinstance(value, kind) for value in values)


def test_a_callback_answers_with_a_value_of_its_return_type():
    (callback, *_) = list_values(collections.abc.Callable[[int], bool])
    assert callback(3) is False
    assert list_values(collections.abc.Callable)[0]("x", key=1) is None


def test_type_of_a_class_is_the_class():
    assert list_values(type[Shape]) == [Shape]


def test_an_iterator_gives_each_call_its_items():
    assert [1] in [list(items) for items in list_values(collections.abc.Iterator[typing.Literal[1]])]


class Calls:
    def __init__(self, n: int) -> None:
        self.n = n

    def __call__(self) -> int:
        return self.n

    def twice(self) -> int:
        return self.n * 2


def test_an_object_that_can_be_called_is_compared_by_what_it_holds():
    assert fingerprint(Calls(1)) == fingerprint(Calls(1))
    assert fingerprint(Calls(1)) != fingerprint(Calls(2))
    assert fingerprint(Calls(1).twice) == fingerprint(Calls(1).twice)
    assert fingerprint(Calls(1).twice) != fingerprint(Calls(2).twice)

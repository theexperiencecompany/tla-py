"""Values for the types real code names: paths, streams, callbacks, built-in bases and objects that can be called."""

import collections.abc
import copy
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
from tla_py.snapshot import Snapshot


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
    # Copied, as each call's arguments are: one that can't be is made again.
    values = copy.deepcopy(list_values(hint))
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


@pytest.mark.parametrize("kind", [io.BytesIO, io.StringIO])
def test_a_stream_is_what_it_holds_and_where_it_is(kind: type):
    one = b"ab" if kind is io.BytesIO else "ab"
    fresh, moved, closed = kind(one), kind(one), kind(one)
    moved.read(1)
    closed.close()
    keys = [fingerprint(fresh), fingerprint(moved), fingerprint(closed), fingerprint(kind(one[:1]))]
    assert len(set(keys)) == 4
    assert fingerprint(kind(one)) == keys[0]
    assert fingerprint([fresh, fresh]) != fingerprint([fresh, kind(one)])


def test_streams_and_callable_objects_are_put_back():
    stream, calls = io.StringIO("ab"), Calls(1)
    snapshot = Snapshot([stream, calls])
    stream.read(1)
    stream.write("xyz")
    calls.n = 5
    snapshot.restore()
    assert (stream.getvalue(), stream.tell(), calls.n) == ("ab", 0, 1)

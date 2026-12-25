"""Values for the types real code names: paths, streams, callbacks, built-in bases and objects that can be called."""

import collections.abc
import copy
import datetime
import decimal
import functools
import io
import os
import pathlib
import re
import typing

import pytest

from tla_py.domains import UnlistableTypeError, list_values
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


class Refuses(io.StringIO):
    def write(self, text: str) -> int:
        raise io.UnsupportedOperation("read only")


@pytest.mark.parametrize("stream", [io.StringIO("a\nb", newline="\r\n"), Refuses("ab"), io.BytesIO(b"ab")])
def test_a_stream_goes_back_exactly_as_it_was(stream: io.StringIO):
    before = stream.getvalue()
    snapshot = Snapshot([stream])
    stream.seek(1)
    stream.truncate()
    snapshot.restore()
    assert (stream.getvalue(), stream.tell()) == (before, 0)


def test_one_value_that_can_not_go_back_does_not_stop_the_others():
    stuck, calls = io.BytesIO(b"ab"), Calls(1)
    snapshot = Snapshot([calls, stuck, [calls]])
    stuck.seek(1)
    view = stuck.getbuffer()
    calls.n = 5
    with pytest.raises(BufferError):
        snapshot.restore()
    assert (calls.n, len(view)) == (1, 2)


class Figure:
    __slots__ = ("sides",)


class Square(Figure):
    __slots__ = ("size",)

    def __init__(self) -> None:
        self.size = 1

    @property
    def sides(self) -> int:
        return 4


def test_a_slot_a_property_hides_is_left_alone():
    square = Square()
    snapshot = Snapshot([[square]])
    square.size = 2
    snapshot.restore()
    assert (square.size, square.sides) == (1, 4)


def test_an_ordered_dict_put_in_another_order_has_changed():
    ordered = collections.OrderedDict(a=1, b=2)
    snapshot = Snapshot([ordered])
    assert snapshot.is_unchanged()
    ordered.move_to_end("a")
    assert not snapshot.is_unchanged()


def test_what_a_method_or_a_partial_holds_is_put_back():
    one, other = Calls(1), Calls(1)
    held = [one.twice, functools.partial(print, other)]
    snapshot = Snapshot([held])
    one.n = other.n = 5
    snapshot.restore()
    assert (one.n, other.n) == (1, 1)


def tagged(value: object, tag: str) -> object:
    value.tag = tag
    return value


@pytest.mark.parametrize(
    ("one", "other"),
    [
        (tagged(io.StringIO("a"), "x"), tagged(io.StringIO("a"), "y")),
        (io.StringIO("a", newline="\n"), io.StringIO("a", newline="\r\n")),
        (tagged(functools.partial(print), "x"), tagged(functools.partial(print), "y")),
        (bytearray(b"a"), bytearray(b"b")),
        (iter((1, 2)), iter((1, 3))),
    ],
    ids=["stream attribute", "newline", "partial attribute", "bytearray", "iterator"],
)
def test_values_that_differ_have_different_keys(one: object, other: object):
    assert fingerprint(one) != fingerprint(other)
    assert fingerprint(one) == fingerprint(copy.deepcopy(one))


class WritesText(typing.Protocol):
    def write(self, data: str) -> object: ...


def test_a_value_is_what_its_type_says():
    assert isinstance(list_values(WritesText)[0], io.StringIO)
    assert all(isinstance(pattern.pattern, bytes) for pattern in list_values(re.Pattern[bytes]))
    for hint in (io.RawIOBase, collections.abc.Generator[int, None, None], os.PathLike[bytes]):
        with pytest.raises(UnlistableTypeError):
            list_values(hint)

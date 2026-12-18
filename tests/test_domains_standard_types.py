import datetime
import pathlib
import uuid
from collections.abc import Iterable, Mapping, Sequence
from typing import NewType

from tla_py.domains import list_values
from tla_py.fingerprint import fingerprint

UserId = NewType("UserId", str)


def test_float_bytes_uuid_path_and_dates_are_listed():
    assert 0.5 in list_values(float)
    assert b"a" in list_values(bytes)
    assert uuid.UUID(int=0) in list_values(uuid.UUID)
    assert pathlib.PurePosixPath("a") in list_values(pathlib.PurePosixPath)
    assert any(value.tzinfo is None for value in list_values(datetime.datetime))
    assert any(value.tzinfo is not None for value in list_values(datetime.datetime))
    assert datetime.date(2024, 1, 1) in list_values(datetime.date)


def test_abstract_collections_list_like_their_concrete_forms():
    assert list_values(Sequence[bool]) == list_values(list[bool])
    assert list_values(Iterable[bool]) == list_values(list[bool])
    assert list_values(Mapping[bool, bool]) == list_values(dict[bool, bool])


def test_newtype_lists_its_supertype():
    assert list_values(UserId) == list_values(str)


def test_value_types_fingerprint_by_value():
    assert fingerprint(datetime.date(2024, 1, 1)) == fingerprint(datetime.date(2024, 1, 1))
    assert fingerprint(datetime.date(2024, 1, 1)) != fingerprint(datetime.date(2024, 1, 2))


def test_compiled_patterns_classes_and_functions_fingerprint_by_identity_of_what_they_are():
    import re

    assert fingerprint(re.compile("a+")) == fingerprint(re.compile("a+"))
    assert fingerprint(re.compile("a+")) != fingerprint(re.compile("b+"))
    assert fingerprint(dict) == fingerprint(dict)
    assert fingerprint(print) != fingerprint(len)

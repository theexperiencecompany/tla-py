"""Objects that hold a lock, a module or a read-only view are state like any other."""

import copy
import sys
import threading
import types

import pytest

from tla_py.fingerprint import fingerprint


@pytest.mark.parametrize("make", [threading.Lock, threading.RLock])
def test_a_copied_lock_is_held_when_its_original_is_and_is_its_own(make):
    lock = make()
    lock.acquire()
    held = copy.deepcopy([lock, lock])
    assert held[0] is held[1] is not lock
    assert fingerprint([lock]) == fingerprint([held[0]])
    lock.release()
    assert fingerprint([lock]) != fingerprint([held[0]])
    assert fingerprint([lock]) == fingerprint([copy.deepcopy(lock)])


def test_two_objects_sharing_a_lock_differ_from_two_with_their_own():
    shared = threading.Lock()
    assert fingerprint([shared, shared]) != fingerprint([threading.Lock(), threading.Lock()])


def test_a_module_is_the_same_one_in_every_state():
    assert copy.deepcopy({"by": sys})["by"] is sys
    assert fingerprint(sys) != fingerprint(types)


def test_a_read_only_view_is_what_it_shows():
    shown = {"a": [1]}
    view = types.MappingProxyType(shown)
    copied = copy.deepcopy(view)
    assert fingerprint(copied) == fingerprint(view)
    shown["a"].append(2)
    assert fingerprint(copied) != fingerprint(view)

"""Objects that hold a lock, a module or a read-only view are state like any other."""

import copy
import subprocess
import sys
import threading
import types
from pathlib import Path

import pytest

from tla_py.fingerprint import fingerprint
from tla_py.model import load_model

TLA_PY = str(Path(sys.executable).parent / "tla-py")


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


def test_a_file_s_own_metric_or_logger_is_no_state(tmp_path: Path):
    (tmp_path / "shop.py").write_text(
        "import logging\nimport threading\n\nlog = logging.getLogger('shop')\nsold = 0\n\n"
        "class Metric:\n    def __init__(self):\n        self.lock, self.total = threading.Lock(), 0\n\n"
        "metric = Metric()\n\ndef sell() -> None:\n    global sold\n    sold = 1\n    log.info('sold')\n"
    )
    assert load_model(tmp_path / "shop.py").state_names == ("sold",)


def test_a_copied_view_still_shows_the_dict_copied_with_it():
    shown = {"x": 0}
    copied, view = copy.deepcopy([shown, types.MappingProxyType(shown)])
    copied["x"] = 2
    assert view["x"] == 2
    apart = types.MappingProxyType({"x": 0})
    assert fingerprint([shown, types.MappingProxyType(shown)]) != fingerprint([shown, apart])


def test_the_two_kinds_of_lock_are_told_apart():
    assert fingerprint(threading.Lock()) != fingerprint(threading.RLock())


def test_a_pipeline_in_a_module_variable_leaves_no_half_made_loop(tmp_path: Path):
    """Regression: copying it copied tla-py's own loop too, which Python then complained about on the screen."""
    path = tmp_path / "piped.py"
    path.write_text(
        "import fakeredis\n\nimport tla_py as tla\n\n"
        "r = fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)\ntla.environment(r)\n"
        "held: dict[str, object] = {}\n\n\n@tla.max_calls(1)\nasync def act() -> None:\n"
        "    held['pipe'] = r.pipeline()\n    await r.get('x')\n    held.clear()\n\n\n"
        "def holds() -> bool:\n    return True\n"
    )
    ran = subprocess.run([TLA_PY, str(path)], capture_output=True, text=True, timeout=120, check=False)  # noqa: S603
    assert "Exception ignored" not in ran.stderr + ran.stdout

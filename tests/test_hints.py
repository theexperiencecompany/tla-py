"""A hint only a type checker can resolve costs its own function's values, not the file."""

from pathlib import Path

from tla_py.checker import check
from tla_py.crosscheck import find_differences
from tla_py.model import load_model
from tla_py.tlc import run_tlc
from tla_py.translate import translate

SOURCE = """
from __future__ import annotations
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from somewhere import Client

count = 0
client: Client

def up(by: bool) -> None:
    global count
    count = min(count + by, 2)

def send(client: Client) -> None: ...

def send_all(*clients: Client) -> None: ...

def reset(client: Client | None = None) -> None:
    global count
    count = 0
"""


SETTINGS = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 100}


def test_the_other_functions_are_still_checked(tmp_path: Path):
    path = tmp_path / "hinted.py"
    path.write_text(SOURCE)
    model = load_model(path)
    assert {action.name for action in model.actions} == {"up", "send_all", "reset"}
    assert dict(model.skipped) == {"send": "its parameter client is a Client, which the running module doesn't define"}
    assert "client" in dict(model.untracked)
    assert check(model, **SETTINGS).distinct == 3


def test_tlc_checks_a_file_with_an_unset_name_it_can_not_list(tmp_path: Path):
    path = tmp_path / "unset.py"
    path.write_text(
        "from socket import socket\n\nstream: socket\non = False\n\n"
        "def flip() -> None:\n    global on\n    on = not on\n"
    )
    model = load_model(path)
    assert model.state_names == ("on",)
    tlc = run_tlc(model, translate(model, **SETTINGS), is_strict_throws=False, workdir=tmp_path / "tlc").result
    assert find_differences(model, check(model, **SETTINGS), tlc) == []


INHERITED = """
from __future__ import annotations
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from socket import socket

@dataclass
class Base:
    count: bool

@dataclass
class Order(Base):
    price: socket | None = None

seen = 0

def take(order: Order) -> None:
    global seen
    seen = int(order.count)
"""


def test_an_unresolved_hint_costs_no_inherited_field(tmp_path: Path):
    path = tmp_path / "orders.py"
    path.write_text(INHERITED)
    (action,) = load_model(path).actions
    assert [order.count for (order,) in action.argument_lists] == [False, True]


def test_a_class_s_own_names_resolve_beside_an_unresolved_hint(tmp_path: Path):
    path = tmp_path / "orders.py"
    path.write_text(
        "from dataclasses import dataclass\n\n@dataclass\nclass Order:\n    Flag = bool\n    count: 'Flag'\n"
        "    price: 'Missing' = None\n\ndef take(order: Order) -> None: ...\n"
    )
    (action,) = load_model(path).actions
    assert [order.count for (order,) in action.argument_lists] == [False, True]


BUILDS = """
from dataclasses import dataclass

made = 0

@dataclass
class Item:
    good: bool

    def __post_init__(self) -> None:
        global made
        made += 1

item: Item

def use(other: Item) -> None: ...

def none_made() -> bool:
    return made == 0
"""


def test_listing_values_does_not_change_the_first_state(tmp_path: Path):
    path = tmp_path / "builds.py"
    path.write_text(BUILDS)
    assert [state["made"] for state in load_model(path).initial_states] == [0, 0]


UNTRACKED = """
import threading
from io import BytesIO
from socket import socket

stream: socket
lock = threading.Lock()
on = False

def _open() -> None:
    global stream
    stream = BytesIO()

def create(closed: bool) -> None:
    _open()

def replace() -> None:
    global lock
    lock = threading.Lock()

def flip() -> None:
    global on
    on = not on

def is_unset() -> bool:
    return "stream" not in globals()
"""


def test_a_function_that_writes_what_tla_py_can_not_track_is_left_out_by_name(tmp_path: Path):
    path = tmp_path / "streams.py"
    path.write_text(UNTRACKED)
    model = load_model(path)
    assert [action.name for action in model.actions] == ["flip"]
    skipped = dict(model.skipped)
    assert skipped.keys() == {"create", "replace"}
    assert skipped["create"].startswith("it writes stream, which tla-py can't track as state")
    assert skipped["replace"].startswith("it writes lock, which tla-py can't track as state")

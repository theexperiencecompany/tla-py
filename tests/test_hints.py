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
        "from io import IOBase\n\nstream: IOBase\non = False\n\ndef flip() -> None:\n    global on\n    on = not on\n"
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
    from decimal import Decimal

@dataclass
class Base:
    count: bool

@dataclass
class Order(Base):
    price: Decimal | None = None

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

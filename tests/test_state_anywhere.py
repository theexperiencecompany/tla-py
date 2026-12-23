"""State and actions wherever the code keeps them: objects, methods and other files (issues #55 and #56)."""

import sys
from pathlib import Path

import pytest

from tla_py.checker import check
from tla_py.cli import main
from tla_py.display import show
from tla_py.model import ModelError, load_model
from tla_py.tracking import track
from tla_py.verdict import Outcome, Result

SETTINGS = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 1_000}
SERVICE = """
import asyncio

class TicketService:
    def __init__(self) -> None:
        self.tickets = 1
        self.sold = 0

    async def buy(self) -> None:
        if self.tickets > 0:
            await asyncio.sleep(0)
            self.tickets -= 1
            self.sold += 1

    def is_consistent(self) -> bool:
        return self.sold <= 1

service = TicketService()
"""

COUNTER = """
count = 0

def get_count() -> int:
    return count

def increment() -> None:
    global count
    count += 1
"""
APP = """
class Counter:
    def __init__(self) -> None:
        self.count = 0

    def bump(self) -> None:
        self.count += 1

counter = Counter()
"""
DRIVES_APP = """
from app import counter

def bump() -> None:
    counter.bump()

def small() -> bool:
    return counter.count < 3
"""
READS_SETTINGS = """
import settings

n = 0

def up() -> None:
    global n
    n = min(n + 1, settings.LIMIT)
"""


@pytest.fixture
def project(tmp_path: Path):
    """Write files to a folder, and forget the modules and the path entry loading them adds."""
    before, path = set(sys.modules), list(sys.path)

    def write(**files: str) -> Path:
        for name, source in files.items():
            (tmp_path / f"{name}.py").write_text(source)
        return tmp_path / "model.py"

    yield write
    for name in set(sys.modules) - before:
        del sys.modules[name]
    sys.path[:] = path


def checked(path: Path) -> tuple[Result, tuple[str, ...]]:
    model, tracked = track(load_model(path))
    result = check(model, **SETTINGS)
    model.untouched.verify()
    return result, tracked


@pytest.mark.parametrize("export", ["service.buy", "tla.max_calls(2)(service.buy)"])
def test_a_bound_method_is_an_action(project, export: str):
    rule = "def never_oversold() -> bool:\n    return service.sold <= 1\n"
    source = f"import tla_py as tla\n{SERVICE}\nbuy = {export}\n\n{rule}"
    result, _tracked = checked(project(model=source))
    assert result.outcome is Outcome.INVARIANT
    assert result.trace[-1].state["service"].sold == 2


def test_a_method_that_returns_a_bool_is_a_rule(project):
    result, _tracked = checked(project(model=f"{SERVICE}\nbuy = service.buy\nis_consistent = service.is_consistent\n"))
    assert result.message == "Invariant is_consistent is violated."


def test_a_method_of_an_object_nothing_names_is_skipped_with_a_reason(project):
    model = load_model(project(model=SERVICE.replace("service = TicketService()", "buy = TicketService().buy")))
    assert "no variable of the module holds" in dict(model.not_functions)["buy"]


def test_a_global_of_an_imported_file_is_state(project):
    model = (
        "from typing import Literal\nfrom counter import get_count, increment\n\n"
        "def bump(by: Literal[1]) -> None:\n    if get_count() < 3:\n        increment()\n\n"
        "def small() -> bool:\n    return get_count() < 3\n"
    )
    result, tracked = checked(project(counter=COUNTER, model=model))
    assert tracked == ("counter.count",)
    assert (result.outcome, len(result.trace)) == (Outcome.INVARIANT, 4)


def test_a_function_that_only_changes_an_imported_object_is_an_action(project):
    result, tracked = checked(project(app=APP, model=DRIVES_APP))
    assert tracked == ("app.counter",)
    assert (result.outcome, len(result.trace)) == (Outcome.INVARIANT, 4)
    assert sys.modules["app"].counter.count == 0


def test_an_imported_value_nothing_changes_adds_no_state(project):
    path = project(settings="LIMIT = 3\nNAMES = ['a']\n", model=READS_SETTINGS)
    model, tracked = track(load_model(path))
    assert tracked == ()
    assert check(model, **SETTINGS).distinct == 4


def test_a_cached_value_does_not_leak_between_paths(project):
    source = """
import functools
import tla_py as tla

class Shop:
    def __init__(self) -> None:
        self.price = 1
        self.seen = 0

    @functools.lru_cache(maxsize=None)
    def current(self) -> int:
        return self.price

shop = Shop()
tla.state(shop, name="shop")
order: list[str] = []

@tla.max_calls(1)
async def reprice() -> None:
    order.append("reprice")
    shop.price = 2

@tla.max_calls(1)
async def look() -> None:
    order.append("look")
    shop.seen = shop.current()

def sees_the_new_price() -> bool:
    return order != ["reprice", "look"] or shop.seen == 2
"""
    assert checked(project(model=source))[0].outcome is Outcome.PASSED


TICKETS = """
import tla_py as tla

sold = 0

{action}def buy() -> None:
    global sold
    sold = min(sold + 1, 2)

def sold_out() -> bool:
    return sold == 2
"""


def test_marking_an_invariant_leaves_other_helpers_alone(project):
    source = TICKETS.format(action="") + "@tla.invariant\ndef in_range() -> bool:\n    return sold <= 2\n"
    model = load_model(project(model=source))
    assert [prop.name for prop in model.properties] == ["in_range"]
    assert [action.name for action in model.actions] == ["buy"]


def test_marking_an_action_leaves_other_helpers_alone(project):
    source = TICKETS.format(action="@tla.action\n") + "def reset() -> None:\n    global sold\n    sold = 0\n"
    assert [action.name for action in load_model(project(model=source)).actions] == ["buy"]


NOT_INVARIANTS = {
    "is async": "async def ok() -> bool:\n    return True\n",
    "writes state": "def ok() -> bool:\n    global sold\n    sold = 0\n    return True\n",
    "takes a parameter": "def ok(n: int) -> bool:\n    return True\n",
}


@pytest.mark.parametrize("why", NOT_INVARIANTS)
def test_an_invariant_that_can_not_be_one_is_refused(project, why: str):
    with pytest.raises(ModelError, match="ok is declared invariant"):
        load_model(project(model=f"{TICKETS.format(action='')}@tla.invariant\n{NOT_INVARIANTS[why]}"))


SELLS = """
sold = 0
last_seen = 0

def buy() -> None:
    global sold
    sold = min(sold + 1, 2)
"""
UNMARKED_RULES = {
    "is async": """
async def never_oversold() -> bool:
    return sold <= 1
""",
    "writes last_seen": """
def never_oversold() -> bool:
    global last_seen
    last_seen = sold
    return sold <= 1
""",
}
TRY_LOCK = """
import tla_py as tla

held = False

@tla.action
def try_lock() -> bool:
    global held
    if held:
        return False
    held = True
    return True
"""


@pytest.mark.parametrize("why", UNMARKED_RULES)
def test_a_rule_read_as_an_action_never_passes_as_checked(project, capsys, why: str):
    path = project(model=SELLS + UNMARKED_RULES[why])
    with pytest.raises(SystemExit) as stopped:
        main([str(path)])
    assert stopped.value.code == 3
    out = capsys.readouterr().out
    assert f"doesn't check never_oversold as an invariant: it returns bool and takes no parameters, but it {why}" in out
    assert "No error has been found" not in out


def test_an_action_that_returns_bool_is_checked_once_marked(project, capsys):
    with pytest.raises(SystemExit) as stopped:
        main([str(project(model=TRY_LOCK))])
    assert stopped.value.code == 0
    assert "doesn't check" not in capsys.readouterr().out


def test_a_trace_shows_what_an_object_holds():
    class Item:
        def __init__(self, name: str) -> None:
            self.name = name
            self.parent: object = None

    item = Item("a")
    item.parent = [item]
    assert show({"k": (item,)}).endswith("Item(name='a', parent=[...]),)}")
    assert show([1, "a"]) == "[1, 'a']"


def test_what_tlc_can_not_translate_is_checked_by_running_the_python(project, capsys):
    path = project(model=f"{SERVICE}\nbuy = service.buy\nis_consistent = service.is_consistent\n")
    for options, code in (([], 12), (["--engine", "tlc"], 3)):
        with pytest.raises(SystemExit) as stopped:
            main([str(path), *options])
        assert stopped.value.code == code
    assert "service = TicketService(tickets=-1, sold=2)" in capsys.readouterr().out

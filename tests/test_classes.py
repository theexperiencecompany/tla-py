"""Classes checked as they are, and the guard that keeps the methods tla-py calls from doing harm."""

from pathlib import Path

import pytest

from tla_py.cli import main
from tla_py.domains import UnlistableTypeError, list_values

TICKETS = """
import asyncio
import tla_py as tla

class Tickets:
    def __init__(self) -> None:
        self.left = 1
        self.sold = 0

    async def buy(self) -> None:
        if self.left > 0:
            await asyncio.sleep(0)
            self.left -= 1
            self.sold += 1

    {mark}
    def never_oversold(self) -> bool:
        return self.sold <= 1
"""
HARMFUL = {
    "it writes a file": 'open("made", "w").close()',
    "it changes files": 'os.mkdir("made")',
    "it uses the network": 'socket.create_connection(("127.0.0.1", 1))',
    "it starts or signals a process": 'subprocess.run(["true"])',
    "it changes the process's environment or folder": 'os.environ["TLA_PY_TEST"] = "1"',
    "it starts a thread": "threading.Thread(target=print).start()",
    "it opens a database file": 'sqlite3.connect("made")',
    "it didn't return within 2 seconds": "exec('while True: pass')",
}
COUNTER = """
import os, socket, sqlite3, subprocess, threading

class Counter:
    def __init__(self) -> None:
        self.n = 0

    def up(self) -> None:
        self.n = min(self.n + 1, 3)

    def harm(self) -> None:
        try:
            {harm}
        except BaseException:
            pass
"""

EXITS = """
import sys

n = 0

def leave(code: bool) -> None:
    sys.exit(0)

def up() -> None:
    global n
    n = 1

def small() -> bool:
    return n < 1
"""


@pytest.fixture
def run(tmp_path: Path, monkeypatch, capsys):
    """Check a source file from its own folder; return the exit code and what was printed."""
    monkeypatch.chdir(tmp_path)

    def check(source: str, *options: str) -> tuple[int, str]:
        (tmp_path / "model.py").write_text(source)
        with pytest.raises(SystemExit) as stopped:
            main(["model.py", *options])
        return stopped.value.code, capsys.readouterr().out

    return check


def test_a_marked_method_is_checked_after_every_order_of_calls(run):
    code, out = run(TICKETS.format(mark="@tla.invariant"))
    assert code == 12
    assert "Invariant Tickets.never_oversold is violated" in out
    assert "tickets = Tickets(left=-1, sold=2)" in out


def test_the_printed_replay_of_a_class_reproduces_it(run):
    _, out = run(TICKETS.format(mark="@tla.invariant"))
    schedule = out.split("--class Tickets --replay '")[1].split("'")[0]
    code, replayed = run(TICKETS.format(mark="@tla.invariant"), "--class", "Tickets", "--replay", schedule)
    assert (code, "never_oversold is violated" in replayed) == (12, True)


def test_a_class_without_a_marked_rule_says_only_crashes_are_looked_for(run):
    code, out = run(TICKETS.format(mark=""))
    assert code == 0
    assert "0 invariants. No method is marked @tla.invariant, so this looks only for calls that crash" in out


@pytest.mark.parametrize("reason", HARMFUL)
def test_a_method_that_reaches_outside_is_left_out_by_name(run, tmp_path, reason: str):
    code, out = run(COUNTER.format(harm=HARMFUL[reason]))
    assert f"tla-py calls no Counter.harm: {reason}" in out
    assert "1 methods" in out
    assert "4 distinct states" in out
    assert code == 0
    assert not (tmp_path / "made").exists()


def test_a_constructor_that_reaches_outside_makes_no_object(run, tmp_path):
    code, out = run(
        'class Log:\n    def __init__(self) -> None:\n        open("made", "w")\n    def go(self) -> None: ...\n'
    )
    assert code == 3
    assert "doesn't check the class Log: tla-py can't make one: Log, whose constructor tla-py stopped" in out
    assert not (tmp_path / "made").exists()


def test_state_every_object_shares_is_refused(run):
    code, out = run(
        "class Shared:\n    seen: list[int] = []\n    def add(self) -> None:\n        self.seen.append(1)\n"
    )
    assert code == 3
    assert "its calls change Shared.seen, which every object shares" in out


ONE_BAD_CLASS = """
class Bad:
    def __getattr__(self, name: str) -> object:
        return self.__dict__["fields"][name]
    def go(self) -> None: ...

class Good:
    def __init__(self) -> None:
        self.n = 0
    def up(self) -> None:
        self.n = 1
"""


def test_a_class_whose_own_code_raises_costs_only_itself(run):
    code, out = run(ONE_BAD_CLASS)
    assert code == 0
    assert "doesn't check the class Bad: reading it raised KeyError: 'fields'" in out
    assert "class Good: 1 starting objects" in out


def test_functions_and_classes_of_one_file_are_both_checked_for_crashes(run):
    source = (
        "def fine() -> None: ...\n\nclass Stack:\n    def __init__(self) -> None:\n        self.items: list[int] = []\n"
    )
    source += "    def pop(self) -> int:\n        return self.items.pop()\n"
    assert run(source)[0] == 0
    code, out = run(source, "--crashes")
    assert code == 12
    assert "State 2: <Stack.pop()>" in out


@pytest.mark.parametrize("engine", ["tlc", "python"])
def test_a_call_that_exits_the_program_does_not_end_the_check(run, engine: str):
    code, out = run(EXITS, *(["--engine", "python"] if engine == "python" else []))
    assert code == 12
    assert "Invariant small is violated" in out


def test_an_async_call_that_exits_the_program_does_not_end_the_check(run):
    source = "import asyncio, sys\nn = 0\nasync def leave() -> None:\n    await asyncio.sleep(0)\n    sys.exit(0)\n"
    source += "async def up() -> None:\n    global n\n    n = 1\ndef small() -> bool:\n    return n < 1\n"
    code, out = run(source)
    assert code == 12
    assert "Invariant small is violated" in out


class Pool:
    def __init__(self, size: bool, name: str = "p") -> None:
        if not size:
            raise RuntimeError("a pool needs a size")
        self.name = name


class Wide:
    def __init__(self, a: int = 0, b: int = 0, c: int = 0, d: int = 0, e: int = 0, f: int = 0) -> None:
        self.values = (a, b, c, d, e, f)


class Untyped:
    def __init__(self, size) -> None: ...


def test_a_typed_constructor_lists_the_objects_it_accepts():
    assert [pool.name for pool in list_values(Pool)] == ["", "a", "b", "p"]


def test_a_constructor_with_too_many_combinations_varies_one_default_at_a_time():
    notes: list[str] = []
    made = {wide.values for wide in list_values(Wide, notes)}
    assert (0, 0, 0, 0, 0, -3) in made
    assert (3, 0, 0, 0, 0, 0) in made
    assert (3, 3, 0, 0, 0, 0) not in made
    assert "varied one at a time" in notes[0]


def test_a_constructor_without_hints_is_named():
    with pytest.raises(UnlistableTypeError, match=r"Untyped\.size: a parameter with no type hint"):
        list_values(Untyped)


def test_classes_that_drive_one_other_file_each_start_from_its_first_state(run, tmp_path):
    (tmp_path / "store.py").write_text(
        "total = 0\n\ndef add() -> None:\n    global total\n    total = min(total + 1, 4)\n"
    )
    source = "import store\nimport tla_py as tla\n"
    for name in ("First", "Second"):
        source += f"\nclass {name}:\n    def add(self) -> None:\n        store.add()\n\n"
        source += "    @tla.invariant\n    def small(self) -> bool:\n        return store.total < 3\n"
    code, out = run(source)
    assert code == 12
    assert out.count("State 4: <") == 2
    assert out.count("State 5: <") == 0


def test_a_method_that_replaces_what_tla_py_can_not_track_is_refused(run):
    code, out = run(
        "import threading\n\nlock = threading.Lock()\n\nclass Locks:\n    def renew(self) -> None:\n"
        "        global lock\n        lock = threading.Lock()\n"
    )
    assert code == 3
    assert "doesn't check the class Locks: its calls change lock, which tla-py can't track" in out


def test_in_a_class_that_marks_its_actions_only_those_are_called(run):
    code, out = run(
        "import tla_py as tla\n\nclass Door:\n    def __init__(self) -> None:\n        self.is_open = False\n"
        "    @tla.action\n    def open(self) -> None:\n        self.is_open = True\n"
        "    def helper(self) -> None:\n        self.missing.attribute\n"
    )
    assert code == 0
    assert "class Door: 1 starting objects, 1 methods" in out


def test_state_a_base_class_shares_is_refused_and_put_back(run):
    code, out = run(
        "import tla_py as tla\n\nclass Base:\n    seen: list[int] = []\n\nclass Adds(Base):\n"
        "    def add(self) -> None:\n        self.seen.append(1)\n\nclass Reads(Base):\n"
        "    def read(self) -> None: ...\n\n    @tla.invariant\n    def empty(self) -> bool:\n"
        "        return self.seen == []\n"
    )
    assert "doesn't check the class Adds: its calls change Base.seen, which every object shares" in out
    assert "class Reads: 1 starting objects, 1 methods, 1 invariants" in out
    assert code == 0


@pytest.mark.parametrize("options", [["--emit-tla", "out"], ["-simulate", "-depth", "5"]])
def test_an_option_about_tla_is_not_ignored_for_a_class(run, options: list[str]):
    code, out = run(TICKETS.format(mark="@tla.invariant"), *options)
    assert code == 3
    assert "tla-py checks classes by running the Python directly" in out

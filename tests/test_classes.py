"""Classes checked as they are, and the guard that keeps the methods tla-py calls from doing harm."""

import shlex
import signal
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from tla_py.cli import main
from tla_py.domains import UnlistableTypeError, list_values
from tla_py.guard import guarded, time_limit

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
    assert "doesn't check the class Bad: " in out
    assert "KeyError: 'fields'" in out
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
    def __init__(self, size) -> None:
        self.size = size.no_such_thing.at_all


def test_a_typed_constructor_lists_the_objects_it_accepts():
    assert [pool.name for pool in list_values(Pool)] == ["", "a", "b", "p"]


def test_a_constructor_with_too_many_combinations_is_sampled():
    notes: list[str] = []
    made = {wide.values for wide in list_values(Wide, notes)}
    assert 150 < len(made) <= 200
    assert all({values[position] for values in made} == set(range(-3, 4)) for position in range(6))
    assert notes == ["Wide takes 200 combinations of the values its parts could, a sample"]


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


WRITES_WHEN_MADE = """
from dataclasses import dataclass

@dataclass
class Log:
    loud: bool = False

    def __post_init__(self) -> None:
        open("made", "w")

    def go(self) -> None: ...

def use(log: Log) -> None: ...
"""


@pytest.mark.parametrize("options", [[], ["--class", "Log"], ["--crashes"]])
def test_making_a_record_reaches_nothing_outside(run, tmp_path, options: list[str]):
    _, out = run(WRITES_WHEN_MADE, *options)
    assert "whose constructor tla-py stopped: it writes a file" in out
    assert not (tmp_path / "made").exists()


def test_only_the_chosen_class_is_made(run):
    source = 'class Loud:\n    def __init__(self) -> None:\n        print("LOUD")\n    def go(self) -> None: ...\n\n'
    source += "class Quiet:\n    def go(self) -> None: ...\n"
    code, out = run(source, "--class", "Quiet")
    assert (code, "LOUD" in out) == (0, False)
    assert "LOUD" not in run(source, "--engine", "tlc")[1]


SHARES_THE_MODULE_S_LIST = """
import tla_py as tla

items: list[int] = []
made = 0

class Basket:
    def __init__(self) -> None:
        global made
        made += 1
        self.items = items

    def add(self) -> None:
        if not self.items:
            self.items.append(1)

    @tla.invariant
    def shares(self) -> bool:
        return self.items is items and made == 1
"""


def test_an_object_and_the_module_state_it_was_made_with_stay_one(run):
    code, out = run(SHARES_THE_MODULE_S_LIST)
    assert code == 0, out
    assert "2 distinct states" in out


def test_a_marked_invariant_that_changes_another_file_costs_its_class(run, tmp_path):
    (tmp_path / "store.py").write_text("flag = False\n")
    code, out = run(
        "import store\nimport tla_py as tla\n\nclass Bad:\n    def go(self) -> None: ...\n"
        "    @tla.invariant\n    def never(self):\n        store.flag = True\n        return False\n\n"
        "class Good:\n    def go(self) -> None: ...\n"
    )
    assert "doesn't check the class Bad: Bad.never is declared invariant but changes store.flag" in out
    assert "class Good: 1 starting objects" in out
    assert code == 0


@pytest.mark.parametrize(
    ("body", "rule"),
    [
        (
            "    def __init__(self) -> None:\n        self.seen.append(1)\n    def go(self) -> None: ...\n",
            "Base.seen == []",
        ),
        ("    def go(self) -> None:\n        global lock\n        lock = None\n", "lock is not None"),
    ],
    ids=["constructor", "untracked"],
)
def test_a_refused_class_leaves_nothing_behind(run, body: str, rule: str):
    code, out = run(
        "import threading\nimport tla_py as tla\n\nlock = threading.Lock()\n\nclass Base:\n    seen: list[int] = []\n\n"
        f"class First(Base):\n{body}\nclass Second:\n    def go(self) -> None: ...\n"
        f"    @tla.invariant\n    def fine(self) -> bool:\n        return {rule}\n"
    )
    assert "doesn't check the class First" in out
    assert "class Second: 1 starting objects, 1 methods, 1 invariants" in out
    assert code == 0, out


def test_an_async_method_that_never_yields_is_left_out(run):
    code, out = run(
        "class Spins:\n    async def spin(self) -> None:\n        while True:\n            pass\n"
        "    async def go(self) -> None: ...\n"
    )
    assert "tla-py calls no Spins.spin: it didn't return within 2 seconds" in out
    assert code == 0


def test_the_printed_replay_of_a_crash_reproduces_it(run):
    source = "class Refuses:\n    def go(self) -> None:\n        raise ValueError('no')\n"
    code, out = run(source, "--crashes")
    command = shlex.split(next(line for line in out.splitlines() if line.startswith("Replay it: ")))
    assert command[2:4] == ["tla-py", "model.py"]
    replayed, shown = run(source, *command[4:])
    assert (code, replayed) == (12, 12), shown


def test_a_replay_of_functions_is_not_replayed_on_classes(run):
    source = "import tla_py as tla\n\nn = 0\n\nasync def up() -> None:\n    global n\n    n = 1\n\n"
    source += "def low() -> bool:\n    return n < 1\n\nclass Door:\n    @tla.action\n    def go(self) -> None: ...\n"
    code, out = run(source, "--replay", "init 0; start up 0")
    assert code == 12, out
    assert "can't replay" not in out


def test_a_time_limit_keeps_the_timer_it_interrupts():
    signal.setitimer(signal.ITIMER_REAL, 60)
    try:
        with guarded({}), time_limit():
            pass
        assert 50 < signal.getitimer(signal.ITIMER_REAL)[0] <= 60
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)


def test_an_object_that_can_not_be_copied_costs_only_itself(run):
    code, out = run(
        "class Pool:\n    def __init__(self, busy: bool) -> None:\n"
        "        self.steps = (step for step in ()) if busy else None\n        self.n = 0\n\n"
        "    def take(self) -> None:\n        self.n = min(self.n + 1, 2)\n"
    )
    assert code == 0
    assert "class Pool: 1 starting objects" in out
    assert "tla-py calls Pool: without 1 of its objects, which it can't copy and compare" in out


def test_a_constructor_that_closes_its_file_costs_only_those_objects(run):
    code, out = run(
        "from typing import TextIO\n\nclass Reads:\n    def __init__(self, stream: TextIO | None) -> None:\n"
        "        self.stream = stream\n        self.n = 0\n        if stream:\n            stream.close()\n\n"
        "    def up(self) -> None:\n        self.n = 1\n"
    )
    assert code == 0
    assert "class Reads: 1 starting objects" in out


def test_work_handed_to_a_thread_that_ran_before_is_guarded_too(tmp_path: Path):
    target = tmp_path / "out"
    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(int).result()
        with guarded({}) as guard, pytest.raises(BaseException, match="it writes a file"):
            pool.submit(target.write_text, "x").result()
    assert guard.reason == "it writes a file"
    assert not target.exists()


def test_a_call_that_swallows_its_time_limit_is_stopped_again():
    stopped = 0

    def stubborn() -> None:
        nonlocal stopped
        for _ in range(3):
            try:
                while True:
                    pass
            except BaseException:  # noqa: BLE001 - as a bare except: does
                stopped += 1

    with guarded({}) as guard, time_limit(seconds=0.1):
        stubborn()
    assert stopped == 3
    assert "it didn't return within 0.1 seconds" in guard.reason
    assert signal.getitimer(signal.ITIMER_REAL)[0] == 0

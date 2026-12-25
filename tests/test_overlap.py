"""Two calls at once must end as some order of making them one after the other does; nobody writes that rule."""

import os

import pytest

BANK = """
import asyncio


class Wallet:
    def __init__(self, bank):
        self.bank = bank

    async def pay(self, amount):
        left = await self.bank.balance()
        if left < amount:
            return False
        await self.bank.set_balance(left - amount)
        return True


class LockedWallet(Wallet):
    def __init__(self, bank):
        super().__init__(bank)
        self.lock = asyncio.Lock()

    async def pay(self, amount):
        async with self.lock:
            return await super().pay(amount)
"""
BANK_TESTS = """
import asyncio
from bank import {kind}


class FakeBank:
    def __init__(self):
        self.left = 3

    async def balance(self):
        return self.left

    async def set_balance(self, value):
        self.left = value


def test_pay():
    async def go():
        assert await {kind}(FakeBank()).pay(2)

    asyncio.run(go())
"""


def bank(kind: str) -> dict[str, str]:
    return {"bank.py": BANK, "test_bank.py": BANK_TESTS.format(kind=kind)}


def test_two_payments_at_once_spend_the_same_money(project):
    code, out = project(bank("Wallet"), "bank.py", "--tests", "test_bank.py")
    assert "Two calls at once end in a way that making them one after the other never does" in out
    assert "the first call, Wallet.pay(2), gives True" in out
    assert "the second call, Wallet.pay(2), gives True" in out
    assert out.count("one after the other: the first gives True, and the second gives False") == 1
    assert "the test's own stand-ins (balance, set_balance) were made to pause" in out
    # Nobody wrote a rule, so there is no verdict.
    assert code == 3


def test_with_tests_once_the_tests_run_once(project):
    counted = "\nopen('runs.txt', 'a').write('x')\n"
    files = {"runs.txt": "", **bank("Wallet")}
    files["test_bank.py"] = files["test_bank.py"].replace(
        "    asyncio.run(go())\n", f"    {counted.strip()}\n    asyncio.run(go())\n"
    )
    read = "import atexit; atexit.register(lambda: print('runs:', len(open('runs.txt').read())))"
    code, out = project(files, "bank.py", "--tests", "test_bank.py", "--tests-once", first=read)
    assert "runs: 1\n" in out
    assert "at once" not in out
    assert code == 3
    _, out = project(files, "bank.py", "--tests", "test_bank.py", first=read)
    assert "Two calls at once" in out and "runs: 1\n" not in out


def test_a_race_is_not_replayed_when_the_tests_may_run_only_once(project):
    replay = ("--tests", "test_bank.py::test_pay", "--replay", "at-once 0 0 own", "--tests-once")
    code, out = project(bank("Wallet"), "bank.py", *replay)
    assert code == 2 and "replaying a race runs its test again several times" in out


# Python warns when a process with threads is copied, and from 3.14 on of what decides which event loop a test gets.
@pytest.mark.parametrize(
    "first", ["", "import threading\nthreading.Thread(target=threading.Event().wait, daemon=True).start()\n"]
)
def test_a_project_that_takes_warnings_for_errors_is_looked_at_too(project, first):
    files = bank("Wallet")
    files |= {"pytest.ini": "[pytest]\nfilterwarnings = error\n", "test_bank.py": first + files["test_bank.py"]}
    _, out = project(files, "bank.py", "--tests", "test_bank.py")
    assert "Two calls at once end in a way that making them one after the other never does" in out


@pytest.mark.skipif(not hasattr(os, "fork"), reason="without fork every run shares one process")
def test_a_test_that_ends_the_copy_it_runs_in_is_told(project):
    files = bank("Wallet")
    files["test_bank.py"] += """

IMPORTED_IN = os.getpid()


def test_break():
    if os.getpid() != IMPORTED_IN:
        os.abort()
"""
    files["test_bank.py"] = "import os\n" + files["test_bank.py"]
    _, out = project(files, "bank.py", "--tests", "test_bank.py")
    assert "1 of the tests broke off when run again" in out
    assert "Two calls at once end in a way that making them one after the other never does" in out


# macOS ends a copy of a process that asks the system for its proxies in both.
def test_code_that_asks_the_system_for_its_proxies_is_looked_at_too(project):
    files = bank("Wallet")
    asks = "import urllib.request\nurllib.request.getproxies()\n"
    files["bank.py"] = asks + files["bank.py"].replace(
        "        left = await", "        urllib.request.getproxies()\n        left = await"
    )
    _, out = project(files, "bank.py", "--tests", "test_bank.py")
    assert "Two calls at once end in a way that making them one after the other never does" in out


def test_a_lock_across_the_payment_leaves_nothing_to_report(project):
    _, out = project(bank("LockedWallet"), "bank.py", "--tests", "test_bank.py")
    assert "to make their async calls at once" in out
    assert "nothing to report" in out.splitlines()[-1]


def test_a_finding_replays_and_says_when_it_is_fixed(project):
    code, out = project(bank("Wallet"), "bank.py", "--tests", "test_bank.py::test_pay", "--replay", "at-once 0 0 own")
    assert "Replayed." in out
    assert "the second call, Wallet.pay(2), gives True" in out
    assert code == 12
    locked = BANK.replace("Wallet", "Open").replace("LockedOpen", "Wallet")
    fixed = {**bank("Wallet"), "bank.py": locked}
    code, out = project(fixed, "bank.py", "--tests", "test_bank.py::test_pay", "--replay", "at-once 0 0 own")
    assert "that no longer happens" in out
    assert code == 0


LAZY = """
class Lazy:
    def __init__(self, connect):
        self.connect = connect
        self.connection = None

    async def get(self):
        if self.connection is None:
            self.connection = await self.connect()
        return self.connection


class Jobs:
    def __init__(self, work):
        self.work = work
        self.running = set()

    async def run(self, name):
        if name in self.running:
            return "already running"
        self.running.add(name)
        try:
            return await self.work(name)
        finally:
            self.running.discard(name)
"""


def test_two_first_callers_each_get_a_connection_of_their_own(project):
    tests = """
import asyncio
from unittest.mock import AsyncMock
from lazy import Lazy


def test_get():
    lazy = Lazy(AsyncMock(side_effect=object))
    asyncio.run(lazy.get())
"""
    _, out = project({"lazy.py": LAZY, "test_lazy.py": tests}, "lazy.py", "--tests", "test_lazy.py")
    assert "one after the other they get the same one, and here each gets its own" in out


def test_answers_that_differ_only_by_the_time_of_day_are_one_line(project):
    tests = """
import asyncio
import datetime
from unittest.mock import AsyncMock
from lazy import Lazy


def test_get():
    asyncio.run(Lazy(AsyncMock(side_effect=lambda: datetime.datetime.now())).get())
"""
    _, out = project({"lazy.py": LAZY, "test_lazy.py": tests}, "lazy.py", "--tests", "test_lazy.py")
    assert out.count("one after the other: the first gives datetime.datetime(") == 1


@pytest.mark.skipif(not hasattr(os, "fork"), reason="without fork every run shares one process")
def test_every_run_starts_from_what_the_modules_hold_at_first(project):
    tests = """
import asyncio
from lazy import Lazy


async def connect():
    return object()


shared = Lazy(connect)


def test_get():
    asyncio.run(shared.get())
"""
    _, out = project({"lazy.py": LAZY, "test_lazy.py": tests}, "lazy.py", "--tests", "test_lazy.py")
    assert "one after the other they get the same one, and here each gets its own" in out


def test_an_answer_that_says_the_code_is_busy_is_no_race(project):
    tests = """
import asyncio
from unittest.mock import AsyncMock
from lazy import Jobs


def test_run():
    assert asyncio.run(Jobs(AsyncMock(return_value="done")).run("a")) == "done"
"""
    _, out = project({"lazy.py": LAZY, "test_lazy.py": tests}, "lazy.py", "--tests", "test_lazy.py")
    assert "nothing to report" in out.splitlines()[-1]


TURNSTILE = """
import asyncio
from collections import deque


class Turnstile:
    def __init__(self):
        self.is_held = False
        self.waiting = deque()

    async def __aenter__(self):
        if self.is_held:
            turn = asyncio.get_running_loop().create_future()
            self.waiting.append(turn)
            await turn
        self.is_held = True

    async def __aexit__(self, *error):
        self.is_held = False
        if self.waiting:
            self.waiting.popleft().set_result(None)
"""
LOCKED_TURNSTILE = """
import asyncio


class Turnstile:
    def __init__(self):
        self.lock = asyncio.Lock()

    @property
    def is_held(self):
        return self.lock.locked()

    async def __aenter__(self):
        await self.lock.acquire()

    async def __aexit__(self, *error):
        self.lock.release()
"""
TURNSTILE_TESTS = """
from turnstile import Turnstile


class TestTurnstile(__import__("unittest").IsolatedAsyncioTestCase):
    async def test_enter(self):
        turnstile = Turnstile()
        async with turnstile:
            assert turnstile.is_held
        assert not turnstile.is_held
"""


def test_a_late_call_gets_in_beside_the_one_that_was_let_on(project):
    files = {"turnstile.py": TURNSTILE, "tests/__init__.py": "", "tests/test_turnstile.py": TURNSTILE_TESTS}
    files["pytest.ini"] = "[pytest]\naddopts = --import-mode=importlib\n"
    _, out = project(files, "turnstile.py", "--tests", "tests")
    assert "A call that was waiting and one that came late end as they never do one after the other" in out
    assert "the late call, Turnstile.__aenter__() again as the call it waits for returns, gives None" in out
    _, out = project({**files, "turnstile.py": LOCKED_TURNSTILE}, "turnstile.py", "--tests", "tests")
    assert "nothing to report" in out.splitlines()[-1]


def test_code_without_async_calls_is_not_run_again(project):
    files = {"plain.py": "def add(a, b):\n    return a + b\n"}
    files["test_plain.py"] = "from plain import add\ndef test_add():\n    assert add(1, 2) == 3\n"
    assert "at once" not in project(files, "plain.py", "--tests", "test_plain.py")[1]


def test_an_object_built_call_by_call_is_one_users(project):
    code = """
class Batch:
    def __init__(self, send):
        self.send = send
        self.items = []

    def add(self, item):
        self.items.append(item)
        return self

    async def execute(self):
        items = self.items
        await self.send(items)
        self.items = []
        return items
"""
    tests = """
import asyncio
from unittest.mock import AsyncMock
from batch import Batch


def test_execute():
    batch = Batch(AsyncMock())
    batch.add(1).add(2)
    assert asyncio.run(batch.execute()) == [1, 2]
"""
    _, out = project({"batch.py": code, "test_batch.py": tests}, "batch.py", "--tests", "test_batch.py")
    assert "nothing to report" in out.splitlines()[-1]


def test_which_error_a_call_gets_is_no_race(project):
    code = """
class Door:
    def __init__(self, knock):
        self.knock = knock
        self.is_shut = False

    async def enter(self):
        if self.is_shut:
            raise ConnectionResetError("shut for good")
        await self.knock()
        self.is_shut = True
        raise RuntimeError("nobody home")
"""
    tests = """
import asyncio
import pytest
from unittest.mock import AsyncMock
from door import Door


def test_enter():
    with pytest.raises(RuntimeError):
        asyncio.run(Door(AsyncMock()).enter())
"""
    _, out = project({"door.py": code, "test_door.py": tests}, "door.py", "--tests", "test_door.py")
    assert "Two calls at once" not in out

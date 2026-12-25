"""Orders of steps that can't matter are skipped, and nothing the search of every order finds is missed.

Each trap is a model whose bug only some orders show, and a wrong claim about what two steps share under which
those orders look alike. Taking the claim to be true must lose the bug; otherwise the model tests nothing.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from tests.fuzz.diamonds import misjudged_pairs
from tla_py import footprints, orders
from tla_py.checker import check
from tla_py.footprints import Footprint, Shared, Slot
from tla_py.model import load_model
from tla_py.outside import forgetting_imports
from tla_py.realcode import Access, EnvironmentDeclarationError
from tla_py.tasks import ReplayDivergedError, UnkeyableValueError
from tla_py.verdict import Outcome, Result

SETTINGS = {
    "is_strict_throws": False,
    "should_check_deadlock": False,
    "max_states": 20_000,
    "max_tasks": 2,
    "max_faults": 0,
}
HEADER = """import asyncio
import time
import uuid

import fakeredis
from redis.exceptions import RedisError, WatchError

import tla_py as tla

r = fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)
tla.environment(r)


def _peek(key: str) -> str | None:
    return tla.peek(r.get(key))

"""


def run(tmp_path: Path, source: str, *, skip_orders: bool = True, **settings: object) -> Result:
    path = tmp_path / "model.py"
    path.write_text(HEADER + source)
    return check(load_model(path), **{**SETTINGS, **settings}, skip_orders=skip_orders)


def labels(result: Result) -> list[str]:
    return [step.label for step in result.trace]


# ------------------------------------------------------------------- skipping

UNRELATED = """
@tla.max_calls(1)
async def first() -> None:
    for i in range(4):
        await r.set(f"a{i}", "1", nx=True)


@tla.max_calls(1)
async def second() -> None:
    for i in range(4):
        await r.set(f"b{i}", "1", nx=True)


def holds() -> bool:
    return True
"""


def test_two_requests_that_share_nothing_are_taken_in_few_orders(tmp_path: Path):
    every = run(tmp_path, UNRELATED, skip_orders=False)
    fewer = run(tmp_path, UNRELATED)
    assert every.outcome is fewer.outcome is Outcome.PASSED
    assert every.distinct > 1_900
    assert fewer.distinct < 60
    assert fewer.skipped_steps > 0


def test_methods_of_one_service_object_are_told_apart_by_what_they_touch(tmp_path: Path):
    """Both requests hold the service while they wait, and neither changes it."""
    source = """
class Service:
    def __init__(self) -> None:
        self.prefix = "job:"

    async def claim(self, name: str) -> None:
        for i in range(3):
            await r.set(f"{self.prefix}{name}{i}", "1")


service = Service()


@tla.max_calls(1)
async def first() -> None:
    await service.claim("a")


@tla.max_calls(1)
async def second() -> None:
    await service.claim("b")


def holds() -> bool:
    return True
"""
    every = run(tmp_path, source, skip_orders=False)
    fewer = run(tmp_path, source)
    assert every.outcome is fewer.outcome is Outcome.PASSED
    assert fewer.distinct < every.distinct / 5


def test_every_call_that_may_fail_still_fails_once(tmp_path: Path):
    """An injected failure is one per behaviour, so a request that fails keeps the other from failing."""
    source = UNRELATED.replace("range(4)", "range(2)").replace("return True", "return _peek('b0') or not _peek('b1')")
    every = run(tmp_path, source, skip_orders=False, max_faults=1)
    fewer = run(tmp_path, source, max_faults=1)
    assert every.outcome is fewer.outcome is Outcome.PASSED
    source = source.replace(
        '        await r.set(f"b{i}", "1", nx=True)\n',
        '        try:\n            await r.set(f"b{i}", "1", nx=True)\n        except RedisError:\n            pass\n',
    )
    every = run(tmp_path, source, skip_orders=False, max_faults=1)
    fewer = run(tmp_path, source, max_faults=1)
    assert every.outcome is fewer.outcome is Outcome.INVARIANT
    assert labels(every) == labels(fewer)


# ---------------------------------------------------------------------- traps


def _claim_steps(monkeypatch: pytest.MonkeyPatch, change: Callable[[Footprint], Footprint]) -> None:
    """Have every step touch what change makes of what it touched."""
    true = footprints.StepNote.footprint
    monkeypatch.setattr(footprints.StepNote, "footprint", lambda *arguments: change(true(*arguments)))


def _without(*things: object) -> Callable[[Footprint], Footprint]:
    dropped = frozenset(things)
    return lambda step: Footprint(step.reads - dropped, step.writes - dropped)


def rules_read_no_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(orders.Orders, "see", lambda self, rules_read: None)


def rules_read_what_they_read_so_far(monkeypatch: pytest.MonkeyPatch) -> None:
    """A choice is judged by the keys the rules had read when it was made."""
    true = orders.Orders._check

    def check_the_steps_only(self: orders.Orders, state: object) -> None:
        visible, self.visible = self.visible, orders.ALWAYS_READ
        true(self, state)
        self.visible = visible

    monkeypatch.setattr(orders.Orders, "_check", check_the_steps_only)


def different_commands_never_meet(monkeypatch: pytest.MonkeyPatch) -> None:
    """A step that reads a key and one that writes it are two commands."""
    _claim_steps(monkeypatch, lambda step: replace(step, reads=step.reads & step.writes))


def code_reads_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    _claim_steps(monkeypatch, lambda step: replace(step, reads=step.reads - set(Shared)))


def a_shared_object_is_seen_to_change(monkeypatch: pytest.MonkeyPatch) -> None:
    """The state's key shows every change to an object, whoever holds it."""
    monkeypatch.setattr(footprints.StepNote, "_changed_unseen", lambda *_: set())


def the_clock_is_no_shared_thing(monkeypatch: pytest.MonkeyPatch) -> None:
    _claim_steps(monkeypatch, _without(Shared.CLOCK))


def every_request_has_a_slot_of_its_own(monkeypatch: pytest.MonkeyPatch) -> None:
    _claim_steps(monkeypatch, _without(Slot(1), Slot(2)))


def any_command_names_its_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """KEYS and the like touch what they return, and the order keys were made in is nothing."""
    monkeypatch.setattr(Access, "whole", property(lambda self: "", lambda self, value: None), raising=False)


def a_transaction_touches_what_it_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    def note(self: footprints.StepNote, access: Access, *rest: object) -> Footprint:
        if access.is_write:
            access.keys = {key: holder for key, holder in access.keys.items() if key[-1] != b"seen"}
        return true(self, access, *rest)

    true = footprints.StepNote.footprint
    monkeypatch.setattr(footprints.StepNote, "footprint", note)


def a_step_put_off_is_taken_some_time(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(orders.Orders, "_comes_back", lambda self, state, branch: False)


def a_task_has_one_step_to_take(monkeypatch: pytest.MonkeyPatch) -> None:
    """Its other step is one more order that can't matter."""
    true = orders._by_task
    monkeypatch.setattr(orders, "_by_task", lambda place: [branches[:1] for branches in true(place)])


def timers_wait_for_nobody(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(orders, "GOES_BY_THE_LOOP", Footprint())


def ids_are_counted_per_task(monkeypatch: pytest.MonkeyPatch) -> None:
    true = footprints.StepNote.footprint

    def note(self: footprints.StepNote, *arguments: object) -> Footprint:
        self.drawn.clear()
        return true(self, *arguments)

    monkeypatch.setattr(footprints.StepNote, "footprint", note)


@dataclass(frozen=True)
class Trap:
    """A model with a bug some orders of its steps show, and the wrong claim that loses it."""

    claim: Callable[[pytest.MonkeyPatch], None]
    source: str


# In most traps the second request does nothing unless the first is under way: taking the first one's steps early,
# as the wrong claim lets the search do, then never shows what the second could see or do in between.
TRAPS = {
    "a rule reads two keys that are there for a moment": Trap(
        rules_read_no_keys,
        """
async def _set_for_a_moment(key: str) -> None:
    await r.set(key, "1")
    await r.delete(key)


@tla.max_calls(1)
async def first() -> None:
    await _set_for_a_moment("a")


@tla.max_calls(1)
async def second() -> None:
    await _set_for_a_moment("b")


def one_at_a_time() -> bool:
    return _peek("a") is None or _peek("b") is None
""",
    ),
    "a rule reads a key only while a flag is set": Trap(
        rules_read_what_they_read_so_far,
        """
is_filling = False
is_open = False


@tla.max_calls(1)
async def fill() -> None:
    global is_filling
    is_filling = True
    await r.set("a", "1")


@tla.max_calls(1)
async def switch() -> None:
    global is_open
    if not is_filling:
        return
    for _ in range(12):
        await r.get("x")
    is_open = True


def is_filled_when_open() -> bool:
    return not is_open or _peek("a") is not None
""",
    ),
    "a key read while another request holds it": Trap(
        different_commands_never_meet,
        """
is_reading = False


@tla.max_calls(1)
async def reader() -> None:
    global is_reading
    is_reading = True
    if await r.get("a") is not None:
        await r.set("bad", "1")


@tla.max_calls(1)
async def writer() -> None:
    if is_reading:
        await r.set("a", "1")
        await r.delete("a")


def nobody_sees_it() -> bool:
    return _peek("bad") is None
""",
    ),
    "a variable another request changes before it is read": Trap(
        code_reads_nothing,
        """
is_reading = False
phase = 0


@tla.max_calls(1)
async def read() -> None:
    global is_reading
    is_reading = True
    await r.get("x")
    seen = phase
    await r.get("x")
    if seen == 1:
        await r.set("bad", "1")


@tla.max_calls(1)
async def change() -> None:
    global phase
    if is_reading:
        phase = 1


def is_unchanged() -> bool:
    return _peek("bad") is None
""",
    ),
    "a list only two requests' locals still hold": Trap(
        a_shared_object_is_seen_to_change,
        """
baskets: dict[str, list[str]] = {"b": []}
is_filling = False


@tla.max_calls(1)
async def fill() -> None:
    global is_filling
    basket = baskets["b"]
    is_filling = True
    await r.get("x")
    basket.append("apple")
    await r.get("x")


@tla.max_calls(1)
async def look() -> None:
    if not is_filling:
        return
    basket = baskets.pop("b")
    await r.get("y")
    is_empty = not basket
    await r.get("y")
    if is_empty:
        await r.set("bad", "1")


def is_filled() -> bool:
    return _peek("bad") is None
""",
    ),
    "an equal list put in the place of another": Trap(
        a_shared_object_is_seen_to_change,
        """
baskets: dict[str, list[str]] = {"b": []}
is_under_way = False


@tla.max_calls(1)
async def bo() -> None:
    global is_under_way
    is_under_way = True
    await r.get("y")
    fresh: list[str] = []
    baskets["b"] = fresh
    await r.get("y")
    fresh.append("bo")
    await r.set("bo", "1")


@tla.max_calls(1)
async def ana() -> None:
    if not is_under_way:
        return
    await r.get("x")
    basket = baskets["b"]
    if await r.get("bo") is not None and not basket:
        await r.set("bad", "1")


def ana_sees_what_bo_put_in() -> bool:
    return _peek("bad") is None
""",
    ),
    "a key that expires before it is read": Trap(
        the_clock_is_no_shared_thing,
        """
gone = False


@tla.max_calls(1)
async def hold() -> None:
    global gone
    await r.set("lock", "1", ex=60)
    gone = await r.get("lock") is None


def lock_is_held() -> bool:
    return not gone
""",
    ),
    "code that reads the time between two awaits": Trap(
        the_clock_is_no_shared_thing,
        """
late = False


@tla.max_calls(1)
async def wait() -> None:
    global late
    await r.set("lock", "1", ex=60)
    started = time.time()
    await r.get("x")
    late = started > 1_767_225_610


def starts_in_time() -> bool:
    return not late
""",
    ),
    "a request that would take the slot of one that ends": Trap(
        every_request_has_a_slot_of_its_own,
        """
async def _take() -> None:
    if await r.get("n") is None:
        await r.set("n", "1")
        if await r.incr("taken") == 2:
            await r.set("bad", "1")


@tla.max_calls(1)
async def ana() -> None:
    await _take()


@tla.max_calls(1)
async def bo() -> None:
    await _take()


def taken_once() -> bool:
    return _peek("bad") is None
""",
    ),
    "the first of all keys": Trap(
        any_command_names_its_keys,
        """
is_under_way = False
first_key = ""


@tla.max_calls(1)
async def ana() -> None:
    global is_under_way, first_key
    is_under_way = True
    await r.set("a", "1")
    first_key = (await r.keys("*"))[0]


@tla.max_calls(1)
async def bo() -> None:
    if is_under_way:
        await r.set("b", "1")


def a_is_first() -> bool:
    return first_key in ("", "a")
""",
    ),
    "a watched key written before the transaction runs": Trap(
        a_transaction_touches_what_it_writes,
        """
is_refused = False


@tla.max_calls(1)
async def ana() -> None:
    global is_refused
    try:
        async with r.pipeline() as pipe:
            await pipe.watch("seen")
            pipe.multi()
            pipe.set("other", "1")
            await pipe.execute()
    except WatchError:
        is_refused = True


@tla.max_calls(1)
async def bo() -> None:
    await r.set("seen", "1")


def goes_through() -> bool:
    return not is_refused
""",
    ),
    "a request beside one that polls forever": Trap(
        a_step_put_off_is_taken_some_time,
        """
is_polling = False
is_broken = False


@tla.max_calls(1)
async def poll() -> None:
    global is_polling
    is_polling = True
    while True:
        await r.get("heartbeat")


@tla.max_calls(1)
async def work() -> None:
    global is_broken
    is_broken = is_polling


def works() -> bool:
    return not is_broken
""",
    ),
    "a task cancelled before its call is answered": Trap(
        a_task_has_one_step_to_take,
        """
async def _claim() -> None:
    try:
        await r.set("claim", "1")
    except asyncio.CancelledError:
        if await r.get("claim") is None:
            await r.set("bad", "1")
        raise


@tla.max_calls(1)
async def cancel() -> None:
    claiming = asyncio.create_task(_claim())
    await r.get("x")
    claiming.cancel()
    try:
        await claiming
    except asyncio.CancelledError:
        pass


def is_claimed() -> bool:
    return _peek("bad") is None
""",
    ),
    "a timeout that fires while a request waits": Trap(
        timers_wait_for_nobody,
        """
is_late = False


@tla.max_calls(1)
async def fetch() -> None:
    global is_late
    try:
        async with asyncio.timeout(5):
            await r.get("x")
    except TimeoutError:
        is_late = True


def is_in_time() -> bool:
    return not is_late
""",
    ),
    "ids that count up over all requests": Trap(
        ids_are_counted_per_task,
        """
is_under_way = False


@tla.max_calls(1)
async def ana() -> None:
    global is_under_way
    is_under_way = True
    await r.get("x")
    await r.set("ana", uuid.uuid1().time)


@tla.max_calls(1)
async def bo() -> None:
    if not is_under_way:
        return
    await r.get("x")
    mine = uuid.uuid1().time
    if mine < int(await r.get("ana") or 0):
        await r.set("bad", "1")


def ana_is_first() -> bool:
    return _peek("bad") is None
""",
    ),
}


@pytest.mark.parametrize("trap", TRAPS.values(), ids=TRAPS.keys())
def test_a_bug_only_some_orders_show_is_found(trap: Trap, tmp_path: Path):
    every = run(tmp_path, trap.source, skip_orders=False)
    fewer = run(tmp_path, trap.source)
    assert every.outcome is fewer.outcome is Outcome.INVARIANT
    assert labels(every) == labels(fewer)


@pytest.mark.parametrize("trap", TRAPS.values(), ids=TRAPS.keys())
def test_the_bug_is_lost_under_the_wrong_claim(trap: Trap, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    trap.claim(monkeypatch)
    assert run(tmp_path, trap.source).outcome is Outcome.PASSED


# ------------------------------------------------------- what else may differ

OTHER_CLIENT = """
server = fakeredis.FakeServer()
r = fakeredis.FakeAsyncRedis(server=server, decode_responses=True)
other = fakeredis.FakeAsyncRedis(server=server, db={db}, decode_responses=True)
tla.environment(r, other)


def nothing_bad() -> bool:
    return _peek("bad") is None
"""
SAME_VERDICT = {
    "two databases of one server": (
        OTHER_CLIENT.format(db=1)
        + """
@tla.max_calls(1)
async def ana() -> None:
    await other.set("k", "1")
    await other.delete("k")


@tla.max_calls(1)
async def bo() -> None:
    if await other.get("k") is not None and await r.get("k") is None:
        await r.set("bad", "1")
""",
        {},
    ),
    "a watched key another client writes": (
        OTHER_CLIENT.format(db=0)
        + """
@tla.max_calls(1)
async def ana() -> None:
    try:
        async with r.pipeline() as pipe:
            await pipe.watch("k")
            pipe.multi()
            pipe.set("j", "1")
            await pipe.execute()
    except WatchError:
        await r.set("bad", "1")


@tla.max_calls(1)
async def bo() -> None:
    await other.set("k", "1")
    await other.delete("k")
""",
        {},
    ),
    "a deadline that moves": (
        """
@tla.max_calls(1)
async def keep() -> None:
    await r.set("k", "1", ex=5)
    await r.expire("k", 50)
    if await r.get("k") is None:
        await r.set("bad", "1")


@tla.max_calls(1)
async def other() -> None:
    await r.set("j", "1", ex=9)
    await r.persist("j")


def is_kept() -> bool:
    return _peek("bad") is None
""",
        {"max_clock_steps": 1},
    ),
    "two failures": (
        """
async def _save(key: str) -> None:
    try:
        await r.set(key, "1")
    except RedisError:
        await r.set(f"lost {key}", "1")


@tla.max_calls(1)
async def ana() -> None:
    await _save("a")


@tla.max_calls(1)
async def bo() -> None:
    await _save("b")


def one_is_saved() -> bool:
    return _peek("lost a") is None or _peek("lost b") is None
""",
        {"max_faults": 2},
    ),
    "a bound on what is searched": (
        """
@tla.max_calls(2)
async def count() -> None:
    await r.incr("n")


@tla.max_calls(1)
async def look() -> None:
    await r.set("a", "1")
    if await r.get("n") == "1":
        await r.set("bad", "1")


@tla.constraint
def is_small() -> bool:
    return int(_peek("n") or 0) < 2


def nothing_bad() -> bool:
    return _peek("bad") is None
""",
        {},
    ),
    "a crash only one order has": (
        """
@tla.max_calls(1)
async def ana() -> None:
    await r.set("a", "1")
    await r.delete("a")


@tla.max_calls(1)
async def bo() -> None:
    if value := await r.get("a"):
        raise KeyError(value)
""",
        {"crashes": True},
    ),
    "a loop that writes and undoes it": (
        """
@tla.max_calls(1)
async def spin() -> None:
    while True:
        await r.set("x", "1")
        await r.delete("x")


@tla.max_calls(1)
async def look() -> None:
    if await r.get("x") is not None:
        await r.set("bad", "1")


def nothing_bad() -> bool:
    return _peek("bad") is None
""",
        {},
    ),
}


@pytest.mark.parametrize(("source", "settings"), SAME_VERDICT.values(), ids=SAME_VERDICT.keys())
def test_the_shortest_trace_to_a_bug_is_the_same(source: str, settings: dict[str, object], tmp_path: Path):
    every = run(tmp_path, source, skip_orders=False, **settings)
    fewer = run(tmp_path, source, **settings)
    assert every.outcome is fewer.outcome
    assert labels(every) == labels(fewer) != []


# ----------------------------------------------------- when tla-py isn't sure

ANA_THEN_BO = """
import contextvars
import functools

{helpers}

async def _visit(name: str) -> None:
    await r.get("x")
    is_first = _registry().setdefault("first", name) == name
    await r.get("x")
    if is_first and name == "bo":
        await r.set("bad", "1")


@tla.max_calls(1)
async def visits() -> None:
    {before}
    await asyncio.gather(_visit("ana"), _visit("bo"))


def ana_is_first() -> bool:
    return _peek("bad") is None
"""
OUT_OF_SIGHT = {
    "a functools cache": (
        """
@functools.cache
def _registry() -> dict[str, str]:
    return {}
""",
        "pass",
        "a functools cache",
    ),
    "a cached property": (
        """
class Service:
    @functools.cached_property
    def registry(self) -> dict[str, str]:
        return {}


service = Service()


def _registry() -> dict[str, str]:
    return service.registry
""",
        "pass",
        "",
    ),
    "a context variable": (
        """
current = contextvars.ContextVar("current")


def _registry() -> dict[str, str]:
    return current.get()
""",
        "current.set({})",
        "",
    ),
}


@pytest.mark.parametrize(("helpers", "before", "why"), OUT_OF_SIGHT.values(), ids=OUT_OF_SIGHT.keys())
def test_state_no_key_shows_turns_skipping_off(helpers: str, before: str, why: str, tmp_path: Path):
    source = ANA_THEN_BO.format(helpers=helpers, before=before)
    every = run(tmp_path, source, skip_orders=False)
    result = run(tmp_path, source)
    assert result.outcome is every.outcome is Outcome.INVARIANT
    assert why in result.why_every_order


@pytest.mark.parametrize(
    ("rule", "marks"),
    [("return True", "@tla.eventually"), ("return True", "@tla.always")],
    ids=["about the future", "about steps"],
)
def test_a_rule_about_more_than_one_state_turns_skipping_off(rule: str, marks: str, tmp_path: Path):
    parameter = "before: tla.Before" if marks == "@tla.always" else ""
    source = f"{UNRELATED.replace('range(4)', 'range(1)')}\n\n{marks}\ndef lasts({parameter}) -> bool:\n    {rule}\n"
    result = run(tmp_path, source)
    assert result.outcome is Outcome.PASSED
    assert (result.skipped_steps, result.why_every_order) == (
        None,
        "the model declares a property about steps or about the future",
    )


def test_a_rule_that_looks_at_all_keys_sees_every_write(tmp_path: Path):
    source = UNRELATED.replace("range(4)", "range(1)").replace(
        "return True", "return tla.peek(r.keys('*')) != ['b0', 'a0']"
    )
    every = run(tmp_path, source, skip_orders=False)
    fewer = run(tmp_path, source)
    assert every.outcome is fewer.outcome is Outcome.INVARIANT
    assert labels(every) == labels(fewer)


# ----------------------------------------------------- what two steps touch

WATCHED = """
@tla.max_calls(1)
async def look() -> None:
    async with r.pipeline() as pipe:
        await pipe.watch("a")
        await r.get("x")


@tla.max_calls(1)
async def write() -> None:
    await r.set("a", "1")


def holds() -> bool:
    return True
"""


def test_letting_go_of_a_watched_key_touches_it(tmp_path: Path):
    """Regression: a write told a transaction that still watched its key, and touched less once that one was over."""
    path = tmp_path / "model.py"
    path.write_text(HEADER + WATCHED)
    pairs, wrong = misjudged_pairs(load_model(path), SETTINGS)
    assert pairs
    assert wrong == []


# -------------------------------------------------------------- deadlock, limits

LOCKS = """
first, second = asyncio.Lock(), asyncio.Lock()


@tla.max_calls(1)
async def ana() -> None:
    async with first:
        await r.get("x")
        async with second:
            await r.get("x")


@tla.max_calls(1)
async def bo() -> None:
    async with second:
        await r.get("x")
        async with first:
            await r.get("x")
"""


def test_two_locks_taken_in_opposite_order_deadlock(tmp_path: Path):
    every = run(tmp_path, LOCKS, skip_orders=False, should_check_deadlock=True)
    fewer = run(tmp_path, LOCKS, should_check_deadlock=True)
    assert every.outcome is fewer.outcome is Outcome.DEADLOCK
    assert labels(every) == labels(fewer)


def test_a_trace_found_first_is_reported_when_the_shortest_is_out_of_reach(tmp_path: Path):
    """Four calls each, and a last one that breaks the rule: every order has more states than may be searched."""
    source = UNRELATED.replace("return True", "return _peek('b3') is None or _peek('a3') is None")
    assert run(tmp_path, source, skip_orders=False, max_states=120).outcome is Outcome.BOUND
    result = run(tmp_path, source, max_states=120)
    assert result.outcome is Outcome.INVARIANT
    assert result.may_be_shorter


def test_a_bug_every_order_finds_within_the_limit_is_found(tmp_path: Path):
    """The first request's many steps meet nothing at first, so they are taken alone, past all the limit allows."""
    source = """
is_saving = False
is_broken = False


@tla.max_calls(1)
async def save() -> None:
    global is_saving
    is_saving = True
    for i in range(40):
        await r.set(f"a{i}", "1")
    is_saving = False


@tla.max_calls(1)
async def look() -> None:
    global is_broken
    if is_saving:
        await r.get("b")
        is_broken = is_saving


def works() -> bool:
    return not is_broken
"""
    every = run(tmp_path, source, skip_orders=False, max_states=60)
    fewer = run(tmp_path, source, max_states=60)
    assert every.outcome is fewer.outcome is Outcome.INVARIANT
    assert labels(every) == labels(fewer)


REALCODE = Path(__file__).parent / "models" / "realcode"
# Not the application code the models check, nor the one whose stand-in never answers, which takes ten seconds to say.
MODELS = [path for path in sorted(REALCODE.glob("*.py")) if not path.stem.endswith("_app") and "stuck" not in path.stem]


def _said(path: Path, **settings: object) -> object:
    try:
        # The application code a model imports keeps what the check before left in it.
        with forgetting_imports():
            result = check(load_model(path), **{**SETTINGS, **settings})
    except (ReplayDivergedError, UnkeyableValueError, EnvironmentDeclarationError) as error:
        return type(error)
    return result.outcome, result.message, labels(result)


@pytest.mark.parametrize("path", MODELS, ids=lambda path: path.stem)
def test_the_models_of_real_code_get_the_same_answer(path: Path):
    for max_faults in (0, 1):
        every = _said(path, max_faults=max_faults, skip_orders=False)
        assert _said(path, max_faults=max_faults, skip_orders=True) == every

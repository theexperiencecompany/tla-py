"""Two Redis servers that hold the same keys, made in another order, are one state unless something can tell."""

from pathlib import Path

import pytest

from tla_py.checker import check
from tla_py.model import load_model
from tla_py.verdict import Outcome, Result

HEADER = """import asyncio

import fakeredis
import tla_py as tla

server = fakeredis.FakeServer()
r = fakeredis.FakeAsyncRedis(server=server, decode_responses=True)
tla.environment(r)


"""


def run(tmp_path: Path, source: str) -> Result:
    path = tmp_path / "model.py"
    path.write_text(HEADER + source)
    settings = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 20_000}
    return check(load_model(path), **settings, max_tasks=3, max_faults=0)


def test_keys_made_in_another_order_are_no_other_state(tmp_path: Path):
    source = """
@tla.max_calls(1)
async def one() -> None:
    for i in range(5):
        await r.set(f"a{i}", "1")


@tla.max_calls(1)
async def two() -> None:
    for i in range(5):
        await r.set(f"b{i}", "1")


def holds() -> bool:
    return tla.peek(r.get("bad")) is None
"""
    result = run(tmp_path, source)
    assert result.outcome is Outcome.PASSED
    # Some 16 places in each of the two requests. It was 7,109 states when the order of the keys counted.
    assert result.distinct < 300


# A request whose two tasks make a key each. Once both are done, only the order of the keys tells which was first.
TWO_WRITERS = """
is_done = False


async def _write(key: str) -> None:
    await r.set(key, "1")


async def _write_there(key: str) -> None:
    await r.get(key)
    _other().set(key, "1")


def _other() -> fakeredis.FakeStrictRedis:
    return fakeredis.FakeStrictRedis(server=server, db=3, decode_responses=True)


@tla.max_calls(1)
async def request() -> None:
    global is_done
    await asyncio.gather(WRITE("a"), WRITE("b"))
    is_done = True
    keys = LOOK
    if keys == WRONG:
        await r.set("bad", "1")


def fine() -> bool:
    return tla.peek(r.get("bad")) is None
"""
# How the request learns which key was made first. fakeredis answers SCAN sorted, so that shows nothing.
LOOKS = {
    "KEYS": ("_write", "await r.keys('*')"),
    "a script": ("_write", "await r.eval(\"return redis.call('KEYS', '*')\", 0)"),
    "the server itself": ("_write", "[key.decode() for key in server.dbs[0]._dict]"),
    # No declared client uses this one, so a look at all its keys goes unnoticed.
    "a database only the code opens": ("_write_there", "_other().keys('*')"),
}
BOTH_ORDERS = pytest.mark.parametrize("wrong", [["a", "b"], ["b", "a"]], ids=["a first", "b first"])


def _filled(write: str, look: str, wrong: list[str]) -> str:
    return TWO_WRITERS.replace("WRITE", write).replace("LOOK", look).replace("WRONG", str(wrong))


@BOTH_ORDERS
@pytest.mark.parametrize(("write", "look"), LOOKS.values(), ids=LOOKS.keys())
def test_code_that_looks_at_all_keys_meets_them_in_both_orders(write: str, look: str, wrong: list[str], tmp_path: Path):
    assert run(tmp_path, _filled(write, look, wrong)).outcome is Outcome.INVARIANT


@BOTH_ORDERS
def test_a_rule_that_looks_at_all_keys_meets_them_in_both_orders(wrong: list[str], tmp_path: Path):
    source = (
        _filled("_write", "[]", wrong)
        + f"""

def none_is_wrong() -> bool:
    return not is_done or tla.peek(r.keys("*")) != {wrong}
"""
    )
    result = run(tmp_path, source)
    assert result.outcome is Outcome.INVARIANT
    assert "none_is_wrong" in result.message


# Each is broken only by the order that is wrong: one is about what must happen some time, the other about each step.
RULES_ON_STATES = {
    "about the future": """
def _is_right() -> bool:
    return tla.peek(r.keys('*')) != WRONG


@tla.leads_to(_is_right)
def rule() -> bool:
    return is_done
""",
    "about a step": """
@tla.always
def rule(before) -> bool:
    return not is_done or [*before.redis] != WRONG
""",
}


@BOTH_ORDERS
@pytest.mark.parametrize("rule", RULES_ON_STATES.values(), ids=RULES_ON_STATES.keys())
def test_a_rule_about_more_than_one_state_meets_them_in_both_orders(rule: str, wrong: list[str], tmp_path: Path):
    source = _filled("_write", "[]", wrong)
    broken = run(tmp_path, f"{source}\n{rule.replace('WRONG', str(wrong))}")
    assert broken.outcome in (Outcome.TEMPORAL, Outcome.STEP_RULE)
    # It is the order that breaks it.
    assert run(tmp_path, f"{source}\n{rule.replace('WRONG', 'None')}").outcome is Outcome.PASSED

"""Whole frameworks checked on their real code: each passes as written, and a bug planted in it is found.

Skipped when the framework isn't installed; CI's frameworks job installs the versions these were checked with.
"""

from pathlib import Path

import pytest

from tla_py.checker import check
from tla_py.model import load_model
from tla_py.replay import replay
from tla_py.verdict import Outcome, Result

FRAMEWORKS = Path(__file__).parent.parent / "examples" / "frameworks"
# The cap is per run, and faults on the Gate would leak its counter: neither is what these rules are about.
SETTINGS = {"is_strict_throws": False, "should_check_deadlock": False, "max_tasks": 1, "max_faults": 0}
REPLAY = {"max_tasks": 1, "max_faults": 0}


def run(name: str, max_states: int = 20_000) -> Result:
    return check(load_model(FRAMEWORKS / f"{name}.py"), **SETTINGS, max_states=max_states)


def test_openai_agents_caps_concurrent_tool_calls():
    pytest.importorskip("agents")
    result = run("openai_agents_tool_cap")
    assert result.outcome is Outcome.PASSED, result.message
    assert result.distinct > 1_000


def test_openai_agents_without_the_cap_runs_three_tools_at_once():
    pytest.importorskip("agents")
    found = run("openai_agents_tool_cap_uncapped")
    assert found.outcome is Outcome.INVARIANT
    assert found.trace[-1].state["Gate"]["active"] == 3
    replayed = replay(load_model(FRAMEWORKS / "openai_agents_tool_cap_uncapped.py"), found.replay, **REPLAY)
    assert replayed.outcome is Outcome.INVARIANT
    assert replayed.trace[-1].state == found.trace[-1].state


def test_langgraph_interrupt_and_resume_keep_each_write_once():
    pytest.importorskip("langgraph")
    result = run("langgraph_interrupt")
    assert result.outcome is Outcome.PASSED, result.message


def test_langgraph_with_writes_applied_twice_is_found():
    pytest.importorskip("langgraph")
    found = run("langgraph_interrupt_double_write")
    assert found.outcome is Outcome.INVARIANT
    assert found.message == "Invariant each_write_lands_once is violated."
    assert found.trace[-1].state["final_log"] == ("prepare", "prepare", "approve", "approve")
    replayed = replay(load_model(FRAMEWORKS / "langgraph_interrupt_double_write.py"), found.replay, **REPLAY)
    assert replayed.trace[-1].state["final_log"] == found.trace[-1].state["final_log"]

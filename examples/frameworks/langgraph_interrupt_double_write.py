"""langgraph_interrupt.py with a bug planted in LangGraph: every task's writes are applied twice.

LangGraph's interrupt and resume, on the real graph: prepare runs once, approve runs again when resumed.

    tla-py examples/frameworks/langgraph_interrupt_double_write.py
"""

import operator
from typing import Annotated, TypedDict

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.pregel import _algo, _loop
from langgraph.types import Command, interrupt

import tla_py as tla


class S(TypedDict):
    messages: Annotated[list, add_messages]
    log: Annotated[list, operator.add]
    approved: bool


saver = InMemorySaver()
side_effects: list = []
prepared_calls = 0
approve_calls = 0


async def _prepare(state):
    global prepared_calls
    prepared_calls += 1
    side_effects.append("prepare")
    return {"messages": [AIMessage("prepared", id="prepared")], "log": ["prepare"]}


async def _approve(state):
    global approve_calls
    approve_calls += 1
    side_effects.append("approve")
    answer = interrupt("approve?")
    return {"messages": [HumanMessage(str(answer), id="answer")], "log": ["approve"], "approved": True}


# The planted bug: LangGraph applies every task's writes to the channels twice.
_apply_writes = _algo.apply_writes


def _apply_twice(checkpoint, channels, tasks, get_next_version, trigger_to_nodes):
    tasks = list(tasks)
    _apply_writes(checkpoint, channels, tasks, get_next_version, trigger_to_nodes)
    return _apply_writes(checkpoint, channels, tasks, get_next_version, trigger_to_nodes)


_loop.apply_writes = _apply_twice


graph = (
    StateGraph(S)
    .add_node("prepare", _prepare)
    .add_node("approve", _approve)
    .add_edge(START, "prepare")
    .add_edge("prepare", "approve")
    .add_edge("approve", END)
    .compile(checkpointer=saver)
)
tla.state(side_effects, name="side_effects")
tla.state(saver.storage, saver.writes, saver.blobs, saver.transcripts, saver.transcript_entries)
tla.opaque(graph)

started = False
resumed = False
waiting = ""
final_log: tuple = ()
final_messages = 0
THREAD = {"configurable": {"thread_id": "t"}}


@tla.max_calls(1)
async def start() -> None:
    global started, waiting
    await graph.ainvoke({"messages": [HumanMessage("hi", id="hi")], "log": [], "approved": False}, THREAD)
    waiting = ",".join((await graph.aget_state(THREAD)).next)
    started = True


@tla.max_calls(1)
async def resume() -> None:
    global resumed, final_log, final_messages
    if not started or resumed:
        return
    out = await graph.ainvoke(Command(resume="yes"), THREAD)
    final_log = tuple(out["log"])
    final_messages = len(out["messages"])
    resumed = True


def interrupt_waits_for_approval() -> bool:
    return not started or waiting == "approve"


def each_write_lands_once() -> bool:
    return not resumed or (final_log == ("prepare", "approve") and final_messages == 3)


def prepare_runs_once_and_approve_reruns() -> bool:
    return not resumed or (prepared_calls == 1 and approve_calls == 2)

"""openai_agents_tool_cap.py with a bug planted in openai-agents: the executor ignores the cap.

Three tool calls, a cap of two, two runs one after the other. Each tool enters and leaves a declared Gate,
so every interleaving of the tool tasks is tried. Needs openai-agents (checked with 0.28.0):

    tla-py examples/frameworks/openai_agents_tool_cap_uncapped.py --max-tasks 1 --max-faults 0

--max-tasks 1 because the cap is per run: two runs in flight may rightly have four tools active.
"""


from agents import Agent, RunConfig, Runner, ToolExecutionConfig
from agents.decorators import tool
from agents.run_internal import tool_execution
from agents.testing import ScriptedModel, assistant_message, function_call

import tla_py as tla


def _fill_every_slot(self, pending_tool_runs) -> None:
    """The planted bug: start every pending tool call, whatever max_function_tool_concurrency says."""
    tool_execution.raise_if_input_guardrail_rejected()
    while pending_tool_runs:
        order, tool_run = pending_tool_runs.popleft()
        self._create_tool_task(tool_run, order)


tool_execution._FunctionToolBatchExecutor._fill_tool_task_slots = _fill_every_slot


class Gate:
    def __init__(self) -> None:
        self.active = 0
        self.peak = 0
        self.total = 0

    async def enter(self) -> None:
        self.active += 1
        self.total += 1
        if self.active > self.peak:
            self.peak = self.active

    async def leave(self) -> None:
        self.active -= 1


gate = Gate()


@tool
async def work(x: str) -> str:
    await gate.enter()
    await gate.leave()
    return x


@tla.max_calls(2)
async def run_once() -> None:
    model = ScriptedModel(
        [
            [
                function_call("work", {"x": "a"}, call_id="c1"),
                function_call("work", {"x": "b"}, call_id="c2"),
                function_call("work", {"x": "c"}, call_id="c3"),
            ],
            [assistant_message("done")],
        ]
    )
    agent = Agent(name="a", model=model, tools=[work])
    await Runner.run(
        agent,
        "go",
        run_config=RunConfig(
            tracing_disabled=True,
            tool_execution=ToolExecutionConfig(max_function_tool_concurrency=2),
        ),
    )


def cap_holds() -> bool:
    return gate.active <= 2 and gate.peak <= 2


tla.environment(gate)

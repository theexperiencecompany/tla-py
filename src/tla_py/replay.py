"""Run one recorded schedule against the real code, step by step, and evaluate every invariant after each step.

A trace from the direct engine ends with its schedule; replaying it rebuilds exactly that behaviour,
injected faults included, without searching. A regression test can call replay() on the schedule of a
bug the checker found, the way a hand-written test would drive the same interleaving with barriers.
"""

import asyncio

from tla_py.environment import CLOCK_EPOCH, environment_of
from tla_py.model import Model
from tla_py.tasks import (
    Applied,
    Call,
    Failed,
    Resume,
    Run,
    Settle,
    Start,
    Tick,
    format_schedule,
    parse_schedule,
    settle_label,
    task_label,
)
from tla_py.verdict import INITIAL_LABEL, Outcome, Result, Step, describe_error, evaluate_properties


class ScheduleError(Exception):
    """A schedule names a step the model can't take where the schedule takes it."""


def replay(
    model: Model,
    schedule: str,
    *,
    max_tasks: int = 2,
    max_faults: int = 1,
    max_clock_steps: int = 1,
    is_strict_throws: bool = False,
) -> Result:
    """Run a schedule; the result's trace is every step it took, up to the first one that breaks a rule."""
    initial, transitions = parse_schedule(model, schedule)
    environment = environment_of(model.module)
    if environment is not None:
        environment.capture()
    loop = asyncio.new_event_loop()
    run = Run(model, loop, max_tasks, max_faults=max_faults, max_clock_steps=max_clock_steps)
    try:
        run.reset(initial)
        trace = [Step(INITIAL_LABEL, run.globals())]
        taken = []
        for transition in (None, *transitions):
            if transition is not None:
                label = _label(run, transition)
                outcome = run.apply(transition, is_strict_throws=is_strict_throws)
                taken.append(transition)
                if isinstance(outcome, Failed):
                    trace.append(Step(label + run.step_note(), {}))
                    message = describe_error(outcome.error, model)
                    return _result(Outcome.EXCEPTION, message, trace, initial, taken)
                if outcome is not Applied.STEPPED:
                    raise ScheduleError(f"step {len(taken)} ({label}) can't be taken here: it gave {outcome.value}")
                trace.append(Step(label + run.step_note(), run.globals()))
            key = run.key()
            failure = evaluate_properties(model, key, run.key, lambda: None, is_strict_throws=is_strict_throws)
            if failure:
                return _result(failure[0], failure[1], trace, initial, taken)
        return _result(Outcome.PASSED, "", trace, initial, taken)
    finally:
        run.close()
        loop.close()
        model.restore(model.initial_states[0])
        if environment is not None:
            environment.restore()


def _label(run: Run, transition: Start | Resume | Call | Settle | Tick) -> str:
    match transition:
        case Start(action=action, arguments=arguments):
            slot = next((index for index, task in enumerate(run.tasks) if task is None), len(run.tasks))
            return task_label(action.label(arguments), slot + 1, is_resume=False)
        case Resume(slot=slot):
            task = run.tasks[slot - 1]
            if task is None:
                raise ScheduleError(f"the schedule resumes task {slot}, but no task {slot} is in flight")
            return task_label(task.label(), slot, is_resume=True)
        case Call(action=action, arguments=arguments):
            return action.label(arguments)
        case Settle(slot=slot):
            return settle_label(slot)
        case Tick():
            deadline = None if run.environment is None else run.environment.next_deadline()
            return "time passes" if deadline is None else f"time passes to +{deadline - CLOCK_EPOCH:g}s"
    raise TypeError(f"not a transition: {transition!r}")


def _result(outcome: Outcome, message: str, trace: list[Step], initial: int, taken: list) -> Result:
    depth = len(trace)
    return Result(outcome, message, trace, depth, depth, depth, 0, (), format_schedule(initial, tuple(taken)))

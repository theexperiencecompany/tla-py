"""Run one recorded schedule against the real code, step by step, and evaluate every invariant after each step.

A trace from the direct engine ends with its schedule; replaying it rebuilds exactly that behaviour,
injected faults included, without searching. A regression test can call replay() on the schedule of a
bug the checker found, the way a hand-written test would drive the same interleaving with barriers.
"""

from tla_py.loop import CheckedLoop
from tla_py.model import Model
from tla_py.realcode import environment_of
from tla_py.schedule import Transition, format_schedule, parse_schedule
from tla_py.tasks import Applied, Failed, Run, describe_failure
from tla_py.verdict import INITIAL_LABEL, Outcome, Result, Step, evaluate_properties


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
    crashes: bool = False,
    expected: tuple[type[BaseException], ...] = (),
    every_order: bool = False,
) -> Result:
    """Run a schedule; the result's trace is every step it took, up to the first one that breaks a rule."""
    initial, transitions = parse_schedule(model, schedule)
    environment = environment_of(model.module)
    if environment is not None:
        environment.capture()
    loop = CheckedLoop()
    run = Run(
        model,
        loop,
        max_tasks,
        max_faults=max_faults,
        max_clock_steps=max_clock_steps,
        crashes=crashes,
        expected=expected,
        every_order=every_order,
    )
    try:
        run.reset(initial)
        trace = [Step(INITIAL_LABEL, run.globals())]
        taken: list[Transition] = []
        for transition in (None, *transitions):
            if transition is not None:
                label = _label(run, transition)
                outcome = run.apply(transition, is_strict_throws=is_strict_throws)
                taken.append(transition)
                if isinstance(outcome, Failed):
                    trace.append(Step(label + run.step_note(), {}))
                    return _result(Outcome.EXCEPTION, describe_failure(outcome, model), trace, initial, taken)
                if outcome is not Applied.STEPPED:
                    raise ScheduleError(f"step {len(taken)} ({label}) can't be taken here: it gave {outcome.value}")
                trace.append(Step(label + run.step_note(), run.globals()))
            failure = evaluate_properties(
                model, run.state_key(), run.state_key, lambda: None, is_strict_throws=is_strict_throws
            )
            if failure:
                return _result(failure[0], failure[1], trace, initial, taken)
        return _result(Outcome.PASSED, "", trace, initial, taken)
    finally:
        run.close()
        loop.close()
        model.restore(model.initial_states[0])
        if environment is not None:
            environment.restore()


def _label(run: Run, transition: Transition) -> str:
    try:
        return run.label(transition)
    except LookupError as error:
        raise ScheduleError(f"the schedule resumes a task that isn't in flight: {error}") from error


def _result(outcome: Outcome, message: str, trace: list[Step], initial: int, taken: list) -> Result:
    depth = len(trace)
    return Result(outcome, message, trace, depth, depth, depth, 0, (), format_schedule(initial, tuple(taken)))

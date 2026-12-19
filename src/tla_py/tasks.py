"""Breadth-first search over the interleavings of async calls, running the real coroutines.

The code runs on real asyncio, on tla-py's own event loop (loop.py): every task it creates, an
action's or one a framework starts with create_task, gather or a TaskGroup, is a task the search
schedules, and every wakeup is a choice the search makes. A suspended coroutine can't be copied, so
a state is reached by replaying its schedule: restore an initial state, then start and resume the
real tasks in the recorded order. Python is deterministic given the schedule (determinism.py makes
the clock, randomness and ids so), so the replay rebuilds the same objects, including what a task's
locals share with module state. The search key is read from the live tasks: each frame's resume
point, its locals, and the values on its evaluation stack (a for loop's iterator, an operand evaluated
before an await), so two schedules that reach the same configuration are searched once.
"""

import asyncio
import contextlib
import copy
import ctypes
import dataclasses
import enum
import functools
import gc
import inspect
import os
import sys
import sysconfig
import time
import types
import warnings
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from tla_py import determinism
from tla_py.determinism import CLOCK_EPOCH, clock, streams
from tla_py.fingerprint import UnsupportedValueError, fingerprint
from tla_py.liveness import Tracker, Unit
from tla_py.loop import CheckedLoop
from tla_py.model import Action, Model, State
from tla_py.realcode import (
    EXPECTED_ATTRIBUTE,
    IO_CODE,
    MAX_CALLS_ATTRIBUTE,
    Environment,
    Pending,
    environment_of,
    is_injected,
)
from tla_py.realcode import step as io_step
from tla_py.task_keys import StateWalk
from tla_py.verdict import (
    INITIAL_LABEL,
    ModelBehaviorError,
    Outcome,
    Result,
    Step,
    describe_error,
    evaluate_properties,
    is_user_throw,
)

ASYNCIO_DIRECTORY = os.path.dirname(asyncio.__file__)
LIBRARY_DIRECTORIES = tuple({sysconfig.get_paths()["stdlib"], sysconfig.get_paths()["purelib"]})
ASYNCIO_PRIMITIVES = (
    asyncio.Lock,
    asyncio.Event,
    asyncio.Semaphore,
    asyncio.Condition,
    asyncio.Queue,
)
ITERATOR_TYPES = tuple(
    type(iterator)
    for iterator in (
        iter([]),
        iter(()),
        iter(range(0)),
        iter({}),
        iter({}.values()),
        iter({}.items()),
    )
)
BAD_YIELD = "got bad yield"


@types.coroutine
def _suspend() -> Iterator[None]:
    yield


async def _probe(error: Exception | None) -> None:
    if error is None:
        await _suspend()
        return
    try:
        raise error
    except type(error):
        await _suspend()


@functools.cache
def _exception_slot_offset() -> int:
    """Find where a coroutine keeps the exception its except clause handles; CPython doesn't expose it.

    Python leaves None there after a handler ends and NULL before any, a difference that changes
    nothing a task does next, so the key reads the slot to tell None from the stack's own values.
    """
    marker = LookupError("probe")
    handling, idle = _probe(marker), _probe(None)
    handling.send(None)
    idle.send(None)
    try:
        for offset in range(16, 96, 8):
            if (
                ctypes.c_void_p.from_address(id(handling) + offset).value == id(marker)
                and ctypes.c_void_p.from_address(id(idle) + offset).value is None
            ):
                return offset
    finally:
        handling.close()
        idle.close()
    raise RuntimeError(f"tla-py can't read a coroutine's handled exception on Python {sys.version.split()[0]}")


class SharedStateError(Exception):
    """A task holds a list, dict or set across an await that module state or another task also holds."""


class UnschedulableAwaitError(Exception):
    """A task awaits something asyncio itself can't wait on, such as a value that is no future."""


class UnkeyableValueError(Exception):
    """A suspended task holds a value tla-py can't compare across states."""


class ReplayDivergedError(Exception):
    """Replaying a recorded schedule reached a different state than recording it did."""


@dataclass(frozen=True)
class LockState:
    """An asyncio.Lock as state: whether it is held, the tasks queued for it, and whether the first was woken."""

    locked: bool
    waiters: tuple[int, ...]
    woken: bool

    def __repr__(self) -> str:
        waiting = f", task {', '.join(map(str, self.waiters))} waiting" if self.waiters else ""
        return f"<Lock {'locked' if self.locked else 'unlocked'}{waiting}>"


@dataclass(frozen=True)
class PrimitiveState:
    """A module-level asyncio.Event, Semaphore, Condition or Queue as state: its value and the tasks waiting."""

    kind: str
    value: object
    waiters: tuple[int, ...]

    def __repr__(self) -> str:
        waiting = f", task {', '.join(map(str, self.waiters))} waiting" if self.waiters else ""
        return f"<{self.kind} {self.value!r}{waiting}>"


@dataclass(frozen=True)
class Start:
    action: Action
    arguments: tuple[object, ...]
    choices: tuple[int, ...] = ()


@dataclass(frozen=True)
class Resume:
    slot: int
    choices: tuple[int, ...] = ()


@dataclass(frozen=True)
class Call:
    action: Action
    arguments: tuple[object, ...]
    choices: tuple[int, ...] = ()


@dataclass(frozen=True)
class Settle:
    """The I/O request a task waits on is answered: the stand-in runs it, or it fails."""

    slot: int
    choices: tuple[int, ...] = ()


@dataclass(frozen=True)
class Tick:
    """Logical time passes to the next moment a stand-in changes by itself, such as a key expiring."""

    choices: tuple[int, ...] = ()


@dataclass(frozen=True)
class Fire:
    """Logical time passes to the next timer (asyncio.timeout, wait_for, call_later), which fires."""

    index: int = 0
    choices: tuple[int, ...] = ()


Transition = Start | Resume | Call | Settle | Tick | Fire


class Applied(enum.Enum):
    STEPPED = "stepped"
    DISABLED = "disabled"
    REJECTED = "rejected"


@dataclass(frozen=True)
class Failed:
    """A transition raised an error the check reports: an interpreter error, or any error under --strict-throws.

    In crash mode also any error the model doesn't expect; what says which of these the error was.
    """

    error: BaseException
    what: str = ""


@dataclass
class _Task:
    """A task in flight: an action's (in a slot) or one the code under check created (a child)."""

    task: asyncio.Task
    number: int
    # The name its random numbers are drawn under, and that keys it: the same on every replay.
    name: str
    action: Action
    arguments: tuple[object, ...] = ()
    parent: "_Task | None" = None
    children: int = 0

    @property
    def is_child(self) -> bool:
        return self.parent is not None

    @property
    def coroutine(self) -> object:
        return self.task.get_coro()

    @property
    def root(self) -> "_Task":
        return self if self.parent is None else self.parent.root

    def label(self) -> str:
        if self.parent is None:
            return self.action.label(self.arguments)
        coroutine = self.coroutine
        return f"{getattr(coroutine, '__qualname__', type(coroutine).__qualname__)}()"

    def has_started(self) -> bool:
        coroutine = self.coroutine
        if isinstance(coroutine, types.CoroutineType):
            return inspect.getcoroutinestate(coroutine) != inspect.CORO_CREATED
        return True


def task_label(call_label: str, slot: int, *, is_resume: bool) -> str:
    """Name a task step the same way for both engines."""
    return f"{call_label}{' resumes' if is_resume else ''} [task {slot}]"


class Run:
    """A live configuration: module state plus the suspended tasks, rebuilt from a schedule."""

    def __init__(
        self,
        model: Model,
        loop: CheckedLoop,
        max_tasks: int,
        *,
        max_faults: int = 1,
        max_clock_steps: int = 1,
        crashes: bool = False,
        expected: tuple[type[BaseException], ...] = (),
        every_order: bool = False,
    ) -> None:
        self.model = model
        self.every_order = every_order
        self.own_code = str(_package_root(model.path))
        self.loop = loop
        self.max_tasks = max_tasks
        self.tasks: list[_Task | None] = [None] * max_tasks
        self.children: list[_Task] = []
        self.environment: Environment | None = environment_of(model.module)
        self.faults_left = max_faults
        self.clock_steps_left = max_clock_steps
        self.crashes = crashes
        self.expected = expected
        self.calls: dict[str, int] = {}
        # How many times each action ran this replay: names its task's random stream.
        self.runs: dict[str, int] = {}
        # What the last transition did at its I/O calls: the outcomes it could pick at each, and its trace notes.
        self.options: tuple[int, ...] = ()
        self.notes: list[str] = []
        self.last_slot: int | None = None
        self._by_task: dict[int, _Task] = {}
        self.closing = False
        loop.on_task_created = self._adopt
        loop.stream_name = self._stream_name

    @classmethod
    def replay(
        cls,
        model: Model,
        loop: CheckedLoop,
        max_tasks: int,
        initial: int,
        schedule: tuple[Transition, ...],
        **settings: object,
    ) -> "Run":
        """Rebuild the configuration a schedule reaches; every step of it was a real step when it was recorded."""
        run = cls(model, loop, max_tasks, **settings)  # type: ignore[arg-type]
        run.reset(initial)
        for transition in schedule:
            # A recorded step never failed; a task that ended with its own error did step.
            outcome = run.apply(transition, is_strict_throws=False)
            if outcome is not Applied.STEPPED:
                run.close()
                raise ModelBehaviorError(f"replaying a recorded schedule gave {outcome} at {transition}; is it random?")
        return run

    def reset(self, initial: int) -> None:
        """Bind the initial state: the module's, every stand-in's, the clock and the random streams."""
        self.loop.reset()
        streams.reset()
        clock.reset()
        self.model.restore(self.model.initial_states[initial])
        if self.environment is not None:
            self.environment.restore()

    # ------------------------------------------------------------- tasks

    def _adopt(self, task: asyncio.Task) -> None:
        """Make a task the code under check created into one the search schedules."""
        current = asyncio.current_task(self.loop)
        parent = None if current is None else self._by_task.get(id(current))
        if parent is None:
            # Created by a callback, not a task: it runs for the action of the step that ran the callback.
            parent = self._task_at(self.last_slot) if self.last_slot is not None else None
        if parent is None:
            if self.closing:
                # A discarded replay's finally blocks may start tasks; they are closed with it, never scheduled.
                return
            raise ModelBehaviorError("code under check created a task outside any task tla-py runs")
        parent.children += 1
        child = _Task(
            task,
            self.max_tasks + len(self.children) + 1,
            f"{parent.name}/{parent.children}",
            parent.action,
            parent=parent,
        )
        self.children.append(child)
        self._by_task[id(task)] = child

    def _stream_name(self, task: asyncio.Task | None) -> str:
        found = None if task is None else self._by_task.get(id(task))
        return "<callbacks>" if found is None else found.name

    def _task_at(self, slot: int) -> _Task | None:
        if 1 <= slot <= self.max_tasks:
            return self.tasks[slot - 1]
        index = slot - self.max_tasks - 1
        if 0 <= index < len(self.children) and not self.children[index].task.done():
            return self.children[index]
        return None

    def live(self) -> list[_Task]:
        """Every task in flight: the actions' by slot, then the children in the order they were created."""
        return [task for task in self.tasks if task is not None] + [
            child for child in self.children if not child.task.done()
        ]

    def task_name(self, task: asyncio.Task) -> str:
        found = self._by_task.get(id(task))
        return "<outside>" if found is None else found.name

    # ------------------------------------------------------------- transitions

    def enabled(self) -> list[tuple[Transition, str, str]]:
        """Every transition worth trying here, with the label a trace shows for it and its action's name."""
        free = next((index for index, task in enumerate(self.tasks) if task is None), None)
        transitions: list[tuple[Transition, str, str]] = []
        for action in self.model.actions:
            if self._calls_left(action) == 0:
                continue
            for arguments in action.argument_lists:
                if not action.is_async:
                    transitions.append((Call(action, arguments), action.label(arguments), action.name))
                elif free is not None:
                    label = task_label(action.label(arguments), free + 1, is_resume=False)
                    transitions.append((Start(action, arguments), label, action.name))
        library_turn = None if self.every_order else self._next_library_task()
        for task in self.live():
            pending = self._pending(task)
            if pending is not None and not pending.is_settled:
                transitions.append((Settle(task.number), settle_label(task.number), task.action.name))
            if self._is_runnable(task) and (library_turn is None or self._may_run_now(task, library_turn)):
                transitions.append((Resume(task.number), self.label(Resume(task.number)), task.action.name))
        if self.environment is not None and self.clock_steps_left > 0:
            deadline = self.environment.next_deadline()
            if deadline is not None:
                transitions.append((Tick(), f"time passes to +{deadline - CLOCK_EPOCH:g}s", TICK_NAME))
        if self.clock_steps_left > 0:
            for index, timer in enumerate(self.loop.due_timers()):
                transitions.append((Fire(index), self._timer_label(timer), self._timer_action(timer)))
        return transitions

    def _next_library_task(self) -> _Task | None:
        """The ready task running only library code that asyncio would run first: the first one it scheduled.

        asyncio runs ready tasks first in, first out, so a framework's own tasks never overtake each other;
        only what is outside it (an I/O answer, a timer, a request, the model's own code) changes the order.
        """
        position = {id(handle): index for index, handle in enumerate(self.loop._ready)}  # type: ignore[attr-defined]
        ready = [
            (position[id(handle)], task)
            for task in self.live()
            if not self._runs_own_code(task) and (handle := self.loop.ready_handle(task.task)) is not None
        ]
        return min(ready, key=lambda item: item[0])[1] if ready else None

    def _may_run_now(self, task: _Task, library_turn: _Task) -> bool:
        """Own code runs in any order; a library task runs when it is asyncio's turn, or ends a sleep."""
        if task is library_turn or self._runs_own_code(task):
            return True
        return self.loop.ready_handle(task.task) is None

    def _runs_own_code(self, task: _Task) -> bool:
        frames = self._frames(task) or [task.coroutine]
        return any(
            (code := _code_of(frame)) is not None and _is_own_code(code.co_filename, self.own_code) for frame in frames
        )

    def label(self, transition: Transition) -> str:
        """The label a trace shows for a transition from this configuration."""
        match transition:
            case Start(action=action, arguments=arguments):
                slot = next(
                    (index for index, task in enumerate(self.tasks) if task is None),
                    len(self.tasks),
                )
                return task_label(action.label(arguments), slot + 1, is_resume=False)
            case Resume(slot=slot):
                task = self._task_at(slot)
                if task is None:
                    raise LookupError(f"no task {slot} is in flight")
                return task_label(task.label(), slot, is_resume=not task.is_child or task.has_started())
            case Call(action=action, arguments=arguments):
                return action.label(arguments)
            case Settle(slot=slot):
                return settle_label(slot)
            case Tick():
                deadline = None if self.environment is None else self.environment.next_deadline()
                return "time passes" if deadline is None else f"time passes to +{deadline - CLOCK_EPOCH:g}s"
            case Fire(index=index):
                due = self.loop.due_timers()
                return self._timer_label(due[index]) if index < len(due) else "time passes"
        raise TypeError(f"not a transition: {transition!r}")

    def _timer_label(self, timer: asyncio.TimerHandle) -> str:
        callback = timer._callback  # type: ignore[attr-defined]
        owner = getattr(callback, "__self__", None)
        waiting = getattr(owner, "_task", None)
        target = self._by_task.get(id(waiting)) if isinstance(waiting, asyncio.Task) else None
        what = getattr(callback, "__qualname__", "a timer").replace("._on_timeout", "").lower()
        whose = f" [task {target.number}]" if target is not None else ""
        return f"time passes to +{timer.when() - CLOCK_EPOCH:g}s: {what} fires{whose}"

    def _timer_action(self, timer: asyncio.TimerHandle) -> str:
        owner = getattr(timer._callback, "__self__", None)  # type: ignore[attr-defined]
        waiting = getattr(owner, "_task", None)
        target = self._by_task.get(id(waiting)) if isinstance(waiting, asyncio.Task) else None
        return TICK_NAME if target is None else target.action.name

    def _calls_left(self, action: Action) -> int | None:
        limit = getattr(action.function, MAX_CALLS_ATTRIBUTE, None)
        return None if limit is None else limit - self.calls.get(action.name, 0)

    def apply(self, transition: Transition, *, is_strict_throws: bool) -> Applied | Failed:
        """Take one transition; REJECTED is a sync call that raised its own error, which is not a step."""
        self.notes = []
        self.options = ()
        self.last_slot = None
        counted = isinstance(transition, Start | Call) and self._calls_left(transition.action) is not None
        # A started task always counts; a sync call counts only when it changed something, as only then it steps.
        before = self.core_key() if counted and isinstance(transition, Call) else None
        context = None
        with contextlib.ExitStack() as stack:
            if self.environment is not None:
                context = stack.enter_context(io_step(self.environment, transition.choices, self.faults_left))
            stack.enter_context(determinism.applied())
            faulted = (lambda: context.faulted) if context is not None else (lambda: False)
            outcome = self._apply(transition, is_strict_throws=is_strict_throws, faulted=faulted)
        refused = determinism.take_refusal()
        if refused is not None:
            raise refused
        if context is not None:
            self.faults_left = context.faults_left
            self.options = tuple(context.options)
            self.notes = [*context.notes, *self.notes]
        if counted and outcome is Applied.STEPPED and (before is None or self.core_key() != before):
            name = transition.action.name  # type: ignore[union-attr]
            self.calls[name] = self.calls.get(name, 0) + 1
        return outcome

    def _apply(
        self, transition: Transition, *, is_strict_throws: bool, faulted: Callable[[], bool]
    ) -> Applied | Failed:
        match transition:
            case Call(action=action, arguments=arguments):
                return self._call(action, arguments, is_strict_throws=is_strict_throws, faulted=faulted)
            case Start(action=action, arguments=arguments):
                slot = next((index for index, task in enumerate(self.tasks) if task is None), None)
                if slot is None:
                    return Applied.DISABLED
                coroutine = action.call(copy.deepcopy(arguments))
                if not isinstance(coroutine, types.CoroutineType):
                    raise ModelBehaviorError(f"{action.name} is async but its call returned no coroutine")
                ordinal = self.runs.get(action.name, 0)
                self.runs[action.name] = ordinal + 1
                with self.loop.running():
                    started = self.loop.task(coroutine)
                task = _Task(started, slot + 1, f"{action.name}#{ordinal}", action, copy.deepcopy(arguments))
                self.tasks[slot] = task
                self._by_task[id(started)] = task
                self.last_slot = slot + 1
                return self._step(task, is_strict_throws=is_strict_throws)
            case Resume(slot=slot):
                task = self._task_at(slot)
                if task is None or not self._is_runnable(task):
                    return Applied.DISABLED
                self.last_slot = slot
                if self.loop.ready_handle(task.task) is None:
                    self.loop.wake_sleeper(task.task._fut_waiter)  # type: ignore[attr-defined]
                return self._step(task, is_strict_throws=is_strict_throws)
            case Settle(slot=slot):
                task = self._task_at(slot)
                pending = None if task is None else self._pending(task)
                if pending is None or pending.is_settled:
                    return Applied.DISABLED
                with self.loop.running():
                    pending.settle()
                return Applied.STEPPED
            case Tick():
                deadline = None if self.environment is None else self.environment.next_deadline()
                if deadline is None or self.clock_steps_left == 0:
                    return Applied.DISABLED
                clock.advance_to(deadline)
                self.clock_steps_left -= 1
                return Applied.STEPPED
            case Fire(index=index):
                due = self.loop.due_timers()
                if index >= len(due) or self.clock_steps_left == 0:
                    return Applied.DISABLED
                self.loop.fire(due[index])
                self.clock_steps_left -= 1
                return self._collect(is_strict_throws=is_strict_throws)
        raise TypeError(f"not a transition: {transition!r}")

    def _call(
        self,
        action: Action,
        arguments: tuple[object, ...],
        *,
        is_strict_throws: bool,
        faulted: Callable[[], bool],
    ) -> Applied | Failed:
        ordinal = self.runs.get(action.name, 0)
        self.runs[action.name] = ordinal + 1
        try:
            with streams.of(f"{action.name}#{ordinal}"):
                action.call(copy.deepcopy(arguments))
        except Exception as error:
            if is_injected(error) or faulted() or _caused_by_injection(error):
                # A failed I/O call doesn't undo what the call wrote before it.
                self.notes.append(f"the call ended with {type(error).__name__}")
                return Applied.STEPPED
            if self.crashes:
                return Applied.REJECTED if self._is_expected(error, action) else Failed(error, CRASH)
            if is_strict_throws or not is_user_throw(error, self.model):
                return Failed(error)
            return Applied.REJECTED
        return Applied.STEPPED

    def _step(self, task: _Task, *, is_strict_throws: bool) -> Applied | Failed:
        handle = self.loop.ready_handle(task.task)
        if handle is None:
            return Applied.DISABLED
        self.loop.run_handle(handle)
        return self._collect(is_strict_throws=is_strict_throws)

    def _collect(self, *, is_strict_throws: bool) -> Applied | Failed:
        """After a step: free the slots of actions that ended, and report what ended badly."""
        failed: Failed | None = None
        for index, task in enumerate(self.tasks):
            if task is None or not task.task.done():
                continue
            self.tasks[index] = None
            failed = failed or self._ended(task, is_strict_throws=is_strict_throws)
        for child in self.children:
            if child.task.done() and not child.task.cancelled():
                error = child.task._exception  # type: ignore[attr-defined]
                _refuse(error, child)
                if failed is None and self.crashes and error is not None and self._is_unretrieved(child):
                    failed = Failed(error, UNRETRIEVED)
        for error in self.loop.callback_errors:
            _refuse(error, None)
            if failed is None and (self.crashes or not is_user_throw(error, self.model)):
                failed = Failed(error, IN_CALLBACK)
        self.loop.callback_errors.clear()
        return failed or Applied.STEPPED

    def _ended(self, task: _Task, *, is_strict_throws: bool) -> Failed | None:
        """Classify how an action's task ended; None when it ended in a way the check accepts."""
        if task.task.cancelled():
            self.notes.append("the task was cancelled")
            return None
        error = task.task._exception  # type: ignore[attr-defined]
        task.task._log_traceback = False  # type: ignore[attr-defined]
        if error is None:
            return None
        _refuse(error, task)
        if is_injected(error) or _caused_by_injection(error):
            self.notes.append(f"the task ended with the injected {type(error).__name__}")
            return None
        if self.crashes:
            if self._is_expected(error, task.action):
                self.notes.append(f"the task ended with {type(error).__name__}, which the model expects")
                return None
            return Failed(error, CRASH)
        if is_strict_throws or not is_user_throw(error, self.model):
            return Failed(error)
        if self.environment is not None:
            self.notes.append(f"the task ended with {type(error).__name__}")
        return None

    def _is_expected(self, error: BaseException, action: Action) -> bool:
        declared = getattr(action.function, EXPECTED_ATTRIBUTE, ())
        return isinstance(error, (*self.expected, *declared))

    def _is_unretrieved(self, child: _Task) -> bool:
        """A child task's error nobody will see: it is unretrieved, and the action it ran for has ended."""
        return bool(child.task._log_traceback) and child.root not in self.tasks  # type: ignore[attr-defined]

    def step_note(self) -> str:
        """What the last transition did at I/O calls, and the I/O call its task now waits on, for its trace label."""
        parts = list(self.notes)
        task = None if self.last_slot is None else self._task_at(self.last_slot)
        pending = None if task is None else self._pending(task)
        if pending is not None and not pending.is_settled:
            parts.append(f"waits on {pending.description()}")
        return f": {'; '.join(parts)}" if parts else ""

    def _chain(self, task: _Task) -> tuple[list[object], object]:
        """The task's frames, outermost first, and what the innermost one awaits."""
        frames: list[object] = []
        current: object = task.coroutine
        while True:
            current = _unwrap_async_step(current)
            code = _code_of(current)
            if code is None or _is_leaf_code(code):
                return frames, current
            frames.append(current)
            current = _awaited_by(current)

    def _frames(self, task: _Task) -> list[object]:
        return self._chain(task)[0]

    def _pending(self, task: _Task) -> Pending | None:
        """The I/O request a task waits on, if it waits on one."""
        _frames, leaf = self._chain(task)
        if _code_of(leaf) is IO_CODE:
            found = leaf.cr_frame.f_locals.get("pending")  # type: ignore[union-attr]
            return found if isinstance(found, Pending) else None
        return None

    def _is_runnable(self, task: _Task) -> bool:
        if task.task.done():
            return False
        if self.loop.ready_handle(task.task) is not None:
            return True
        waiting = task.task._fut_waiter  # type: ignore[attr-defined]
        timer = None if waiting is None else self.loop.sleep_timer(waiting)
        if timer is None:
            return False
        timers = self.loop.timers()
        return not timers or timers[0].when() >= timer.when()

    def close(self) -> None:
        """Close the suspended coroutines before the objects they reference are dropped.

        Closing runs a task's finally blocks against the state of this discarded replay; the next replay
        restores state first. An error a task raises while it is closed is not a finding.
        """
        cleanup = contextlib.nullcontext() if self.environment is None else io_step(self.environment, (), 0)
        self.closing = True
        try:
            # Inside a step with no faults left, so cleanup such as a pipeline giving back its connection runs.
            with cleanup, self.loop.running(), determinism.applied():
                for task in reversed(self.live()):
                    _finish_closing(task.coroutine)
        finally:
            for task in [*self.tasks, *self.children]:
                if task is not None:
                    task.task._log_destroy_pending = False  # type: ignore[attr-defined]
                    if task.task.done():
                        task.task._log_traceback = False  # type: ignore[attr-defined]
            determinism.take_refusal()
            self.loop.reset()
        self.tasks = [None] * len(self.tasks)
        self.children = []
        self._by_task.clear()

    # ------------------------------------------------------------------- state

    def _waiter_slots(self) -> dict[int, int]:
        return {
            id(task.task._fut_waiter): task.number  # type: ignore[attr-defined]
            for task in self.live()
            if task.task._fut_waiter is not None  # type: ignore[attr-defined]
        }

    def _lock_state(self, lock: asyncio.Lock, slots: dict[int, int]) -> LockState:
        waiters = list(lock._waiters or ())
        return LockState(
            locked=lock._locked,
            waiters=tuple(slots[id(waiter)] for waiter in waiters if id(waiter) in slots),
            woken=bool(waiters) and waiters[0].done(),
        )

    def _primitive_state(self, value: object, slots: dict[int, int]) -> PrimitiveState:
        waiters: list[object] = list(getattr(value, "_waiters", None) or ())
        waiters += list(getattr(value, "_getters", None) or ()) + list(getattr(value, "_putters", None) or ())
        if isinstance(value, asyncio.Event):
            shown: object = value.is_set()
        elif isinstance(value, asyncio.Semaphore):
            shown = value._value
        elif isinstance(value, asyncio.Queue):
            shown = copy.deepcopy(list(value._queue))  # type: ignore[attr-defined]
        else:
            shown = value.locked()  # type: ignore[attr-defined]
        return PrimitiveState(
            type(value).__name__,
            shown,
            tuple(slots[id(waiter)] for waiter in waiters if id(waiter) in slots),
        )

    def globals(self) -> State:
        """The module state as values, each lock as a LockState; then each stand-in's contents and the time."""
        slots = self._waiter_slots()
        state: State = {}
        for name in self.model.state_names:
            value = getattr(self.model.module, name)
            if isinstance(value, asyncio.Lock):
                state[name] = self._lock_state(value, slots)
            elif isinstance(value, ASYNCIO_PRIMITIVES):
                state[name] = self._primitive_state(value, slots)
            else:
                state[name] = copy.deepcopy(value)
        if self.environment is not None:
            state.update(self.environment.show())
        if clock.elapsed():
            state[TIME_NAME] = f"+{clock.elapsed():g}s"
        return state

    def core_key(self) -> object:
        """Everything that decides what this configuration does next, except how many calls each action has left."""
        walk = StateWalk(self._hook, self.task_name)
        tasks = tuple(
            None if task is None else (task.action.name, fingerprint(task.arguments), self._task_key(task, walk))
            for task in self.tasks
        )
        children = tuple(
            sorted(
                ((child.name, self._task_key(child, walk)) for child in self.children if not child.task.done()),
                key=lambda item: item[0],
            )
        )
        tasks, children = walk.resolve((tasks, children))  # type: ignore[misc]
        module_key = key_of(self.globals(), self.model, self.environment)
        time_key = (self.clock_steps_left, clock.now()) if self.loop.timers() or self.environment else ()
        drawn = streams.positions()
        if drawn:
            # The next task of an action draws from a stream named by how many ran before it.
            children = (*children, ("random", drawn, streams.ticks, tuple(sorted(self.runs.items()))))
        if self.environment is None:
            return (module_key, tasks, children, time_key) if children or time_key else (module_key, tasks)
        environment_key = (self.environment.key(), self.faults_left, *time_key)
        return (module_key, tasks, children, environment_key)

    def state_key(self) -> object:
        """What a rule can read and so must not change: module state, the stand-ins and the calls made."""
        environment = () if self.environment is None else self.environment.key()
        return (key_of(self.globals(), self.model, self.environment), environment, tuple(sorted(self.calls.items())))

    def key(self) -> object:
        """Everything that decides what this configuration does next, as a fingerprint the search stores.

        A framework's state is large, so each part is hashed, as TLC stores a fingerprint of each state; each
        module variable keeps its own hash, so a replay that comes out different can name the variable.
        """
        compact = _compact(self.core_key())
        return compact if not self.calls else (compact, tuple(sorted(self.calls.items())))

    def _hook(self, item: object) -> object | None:
        return _value_hook(item, self.model, self.environment)

    def _task_key(self, task: _Task, walk: StateWalk) -> tuple[object, ...]:
        frames = self._frames(task)
        key: tuple[object, ...] = tuple(
            (
                _code_of(frame).co_filename,  # type: ignore[union-attr]
                _code_of(frame).co_qualname,  # type: ignore[union-attr]
                _frame_of(frame).f_lasti,  # type: ignore[union-attr]
                *self._frame_contents(frame, walk),
            )
            for frame in frames
        )
        pending = self._pending(task)
        if pending is not None:
            request = (
                pending.arguments,
                pending.keywords,
                pending.is_settled,
                pending.result,
                pending.error,
            )
            key += (
                (
                    "io",
                    pending.point.name,
                    self._keyed(request, f"the request {pending.description()}", walk),
                ),
            )
        else:
            waiting = task.task._fut_waiter  # type: ignore[attr-defined]
            if waiting is not None:
                key += (("waits", self._keyed(waiting, "the future it waits on", walk)),)
        if task.task.cancelling() or task.task._must_cancel:  # type: ignore[attr-defined]
            key += (("cancelling", task.task.cancelling(), task.task._must_cancel),)  # type: ignore[attr-defined]
        if task.is_child and not task.has_started():
            key += (("not started", _code_of(task.coroutine) and _code_of(task.coroutine).co_qualname),)  # type: ignore[union-attr]
        return key

    def _keyed(self, value: object, what: str, walk: StateWalk) -> object:
        try:
            return walk.key(value)
        except (UnsupportedValueError, RecursionError) as error:
            raise UnkeyableValueError(
                f"a suspended task holds {what}, and {error}. Declare the object with tla_py.state(...) if it "
                "holds state, tla_py.opaque(...) if it never changes, or tla_py.environment(...) if it does I/O"
            ) from error

    def _frame_contents(self, frame: object, walk: StateWalk) -> tuple[object, object, object]:
        """Key a frame's locals, its evaluation stack, and the exception its except clause handles."""
        values, stack, handled = _frame_parts(frame)
        code = _code_of(frame)
        where = f"{code.co_qualname} ({code.co_filename.rsplit('/', 1)[-1]}:{_frame_of(frame).f_lineno})"  # type: ignore[union-attr]
        locals_key = tuple(
            (name, self._keyed(value, f"local {name} in {where}", walk)) for name, value in values.items()
        )
        handled_key = None if handled is None else self._keyed(handled, f"the exception {where} handles", walk)
        return locals_key, tuple(self._stack_key(item, where, walk) for item in stack), handled_key

    def _stack_key(self, item: object, where: str, walk: StateWalk) -> object:
        if _is_awaiting(item):
            return ("awaiting",)
        if isinstance(item, types.MethodType) and isinstance(item.__self__, asyncio.Lock):
            return ("lock-exit",)
        if isinstance(item, ITERATOR_TYPES):
            return (
                "iterator",
                self._keyed(tuple(_remaining(item)), f"a loop's iterator in {where}", walk),
            )
        return self._keyed(item, f"a value on the stack of {where}", walk)

    def check_sharing(self) -> None:
        """Fail when a suspended task holds a mutable object that state or another task also holds.

        Only frames of the model's own code (files under its directory, not installed packages) are checked:
        a framework's tasks share their own objects, which the key reads in one walk, so it sees every change.
        """
        owned = self.environment.owns if self.environment is not None else _owns_nothing
        owners: dict[int, str] = {}
        for name in self.model.state_names:
            for found in _mutables(getattr(self.model.module, name), owned):
                owners[id(found)] = f"module state {name}"
        if not owners:
            return
        own_code = self.own_code
        for task in self.live():
            for frame in self._frames(task):
                code = _code_of(frame)
                if code is None or not _is_own_code(code.co_filename, own_code):
                    continue
                values, stack, _handled = _frame_parts(frame)
                held = [(f"local {name}", value) for name, value in values.items()]
                held += [("a value on its stack", item) for item in stack if _is_plain(item)]
                for what, value in held:
                    for found in _mutables(value, owned):
                        owner = owners.get(id(found))
                        # Tasks are keyed in one walk, which sees what they share; module state is keyed apart.
                        if owner is not None and owner.startswith("module state"):
                            raise SharedStateError(
                                f"{code.co_qualname} holds {what} across the await at "
                                f"{code.co_filename.rsplit('/', 1)[-1]}:{_frame_of(frame).f_lineno}, and {owner} "
                                f"holds the same {type(found).__name__}. tla-py models values, so another task's "
                                "change to it would go unseen: copy it (list(...), dict(...)) before the await, or "
                                "declare a shared object with tla_py.state(...) or tla_py.opaque(...)"
                            )
                        owners.setdefault(id(found), f"task {task.root.number}")


TICK_NAME = "<clock>"
# How often a long search says how far it got, as TLC does.
PROGRESS_SECONDS = 60
MAX_CLOSE_ATTEMPTS = 1_000
CRASH = "crash"
UNRETRIEVED = "unretrieved"
IN_CALLBACK = "callback"


def _refuse(error: BaseException | None, task: _Task | None) -> None:
    """Raise a tla-py refusal a task ended with (a declaration it can't honour); the code's own errors pass."""
    if error is None or isinstance(error, Exception | asyncio.CancelledError | GeneratorExit):
        if isinstance(error, RuntimeError) and BAD_YIELD in str(error):
            where = "" if task is None else f"{task.label()} [task {task.number}] "
            raise UnschedulableAwaitError(
                f"{where}awaits something that is no asyncio future ({error}); tla-py runs code on asyncio, "
                "so it schedules what asyncio can wait on"
            ) from error
        return
    raise error


def _caused_by_injection(error: BaseException) -> bool:
    """True when an error was raised while handling, or from, an error tla-py injected."""
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        if is_injected(current):
            return True
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return False


def _finish_closing(coroutine: object) -> None:
    """Close a coroutine for good, even one whose finally block awaits.

    close() alone gives up when a finally block awaits again, leaving the coroutine suspended; the
    garbage collector would later run the rest of its finally blocks against whatever state is live then.
    """
    throw = getattr(coroutine, "throw", None)
    if throw is None:
        return
    for _ in range(MAX_CLOSE_ATTEMPTS):
        if _frame_of(coroutine) is None:
            return
        try:
            throw(GeneratorExit)
        except (GeneratorExit, StopIteration):
            return
        except BaseException:
            # An error raised while unwinding ends the coroutine; how a discarded replay unwinds is no finding.
            return
    raise ModelBehaviorError(f"{coroutine.__qualname__} keeps awaiting while it is being closed")  # type: ignore[attr-defined]


def settle_label(slot: int) -> str:
    """Name the step that answers a task's I/O request; its note says what the answer was."""
    return f"I/O answers [task {slot}]"


TIME_NAME = "time"


def _is_own_code(filename: str, own_code: str) -> bool:
    return filename.startswith(own_code) and not filename.startswith(LIBRARY_DIRECTORIES)


def _package_root(path: Path) -> Path:
    """The directory a model's own code lives under: the first above it that is not a package."""
    root = path.parent
    while (root / "__init__.py").exists():
        root = root.parent
    return root


def _owns_nothing(_value: object) -> bool:
    return False


def _is_leaf_code(code: types.CodeType) -> bool:
    return code is IO_CODE or code.co_filename.startswith(ASYNCIO_DIRECTORY)


def _code_of(value: object) -> types.CodeType | None:
    for attribute in ("cr_code", "gi_code", "ag_code"):
        code = getattr(value, attribute, None)
        if isinstance(code, types.CodeType):
            return code
    return None


def _frame_of(value: object) -> types.FrameType | None:
    for attribute in ("cr_frame", "gi_frame", "ag_frame"):
        frame = getattr(value, attribute, None)
        if frame is not None:
            return frame
    return None


def _awaited_by(value: object) -> object:
    for attribute in ("cr_await", "gi_yieldfrom", "ag_await"):
        if hasattr(value, attribute):
            return getattr(value, attribute)
    return None


def _is_async_step(value: object) -> bool:
    return type(value).__name__ in ("async_generator_asend", "async_generator_athrow")


def _unwrap_async_step(value: object) -> object:
    """An async for awaits a step object of the async generator; the generator itself is what runs."""
    if _is_async_step(value):
        return next(
            (item for item in gc.get_referents(value) if isinstance(item, types.AsyncGeneratorType)),
            value,
        )
    return value


def _frame_parts(frame: object) -> tuple[dict[str, object], list[object], object]:
    """Split a suspended coroutine or generator into its bound locals, its evaluation stack, and its handled exception.

    gc.get_referents visits the frame's code object, then every non-empty local slot in order
    (a captured variable's slot always holds its cell), then the stack, then the handled exception.
    """
    code = _code_of(frame)
    live = _frame_of(frame)
    if code is None or live is None:
        return {}, [], None
    values = dict(live.f_locals)
    cells = set(code.co_cellvars)
    slots = sum(1 for name in code.co_varnames if name in cells or name in values)
    slots += sum(1 for name in code.co_cellvars if name not in code.co_varnames) + len(code.co_freevars)
    referents = gc.get_referents(frame)
    start = next(index for index, item in enumerate(referents) if item is code) + 1 + slots
    stack = referents[start:]
    handled: object = None
    if ctypes.c_void_p.from_address(id(frame) + _exception_slot_offset()).value is not None and stack:
        handled = stack.pop()
    # In the code's own order: Python 3.12 caches f_locals, so its order depends on when it was first read.
    values = {name: values[name] for name in (*code.co_varnames, *code.co_cellvars) if name in values}
    return values, stack, handled


def key_of(state: State, model: Model, environment: Environment | None = None) -> object:
    """Key module state, as Run.globals() or TLC's decoded trace gives it."""
    return tuple(_value_key(state[name], model, environment) for name in model.state_names)


def _is_awaiting(item: object) -> bool:
    """True for what an await leaves on the stack: the coroutine, future or iterator it is suspended in."""
    if isinstance(item, types.CoroutineType | types.GeneratorType | asyncio.Future) or _is_async_step(item):
        return True
    return type(item).__name__ == "FutureIter" or (hasattr(item, "send") and hasattr(item, "throw"))


def _is_plain(item: object) -> bool:
    if _is_awaiting(item):
        return False
    return not (isinstance(item, types.MethodType) and isinstance(item.__self__, ASYNCIO_PRIMITIVES))


def _remaining(iterator: object) -> list[object]:
    reduced = iterator.__reduce__()  # type: ignore[attr-defined]
    items = list(reduced[1][0])
    return items[reduced[2] :] if len(reduced) > 2 else items


def _mutables(value: object, owned: Callable[[object], bool] = _owns_nothing) -> Iterator[object]:
    """Yield every list, dict, set or object reachable from a value, through iterators too; not declared objects."""
    stack = [value]
    visited: set[int] = set()
    while stack:
        current = stack.pop()
        if (
            id(current) in visited
            or isinstance(current, (*ASYNCIO_PRIMITIVES, asyncio.Future, asyncio.AbstractEventLoop))
            or owned(current)
        ):
            continue
        visited.add(id(current))
        if isinstance(current, list | set | bytearray | deque):
            yield current
            stack.extend(current)
        elif isinstance(current, dict):
            yield current
            stack.extend(current.keys())
            stack.extend(current.values())
        elif isinstance(current, tuple | frozenset):
            stack.extend(current)
        elif isinstance(current, ITERATOR_TYPES):
            stack.extend(current.__reduce__()[1])  # type: ignore[attr-defined]
        elif hasattr(current, "__dict__") and not callable(current) and not isinstance(current, BaseException):
            yield current
            stack.extend(vars(current).values())


def _value_hook(item: object, model: Model, environment: Environment | None) -> object | None:
    if environment is not None and (declared := environment.key_object(item)) is not None:
        return declared
    if isinstance(item, BaseException):
        user = is_user_throw(item, model) if item.__traceback__ else True
        return ("exception", type(item).__name__, str(item), user, is_injected(item))
    if isinstance(item, asyncio.Lock) and not item._waiters:
        return ("lock", item._locked, (), False)
    if isinstance(item, LockState):
        return ("lock", item.locked, item.waiters, item.woken)
    if isinstance(item, types.MethodType):
        return (
            "method",
            item.__func__.__qualname__,
            fingerprint(item.__self__, lambda inner: _value_hook(inner, model, environment)),
        )
    return None


def _value_key(value: object, model: Model, environment: Environment | None = None) -> object:
    return fingerprint(value, lambda item: _value_hook(item, model, environment))


# ------------------------------------------------------------------------ search


@dataclass(frozen=True)
class _Node:
    parent: object
    label: str
    state: State
    depth: int
    initial: int
    schedule: tuple[Transition, ...]


@dataclass
class _Search:
    model: Model
    loop: CheckedLoop
    max_tasks: int
    is_strict_throws: bool
    max_faults: int = 1
    max_clock_steps: int = 1
    crashes: bool = False
    expected: tuple[type[BaseException], ...] = ()
    every_order: bool = False
    seen: dict[object, _Node] = field(default_factory=dict)
    queue: deque[object] = field(default_factory=deque)
    stepped: set[str] = field(default_factory=set)
    generated: int = 0
    tracker: Tracker = field(init=False)
    outside: set[object] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.tracker = Tracker(self.model)

    def replay(self, node: _Node, extra: tuple[Transition, ...] = ()) -> Run:
        return self.replay_schedule(node.initial, node.schedule + extra)

    def replay_schedule(self, initial: int, schedule: tuple[Transition, ...]) -> Run:
        return Run.replay(
            self.model,
            self.loop,
            self.max_tasks,
            initial,
            schedule,
            max_faults=self.max_faults,
            max_clock_steps=self.max_clock_steps,
            crashes=self.crashes,
            expected=self.expected,
            every_order=self.every_order,
        )

    def fresh(self, node: _Node, key: object) -> Run:
        """Replay a node to expand it, and fail loud when the replay doesn't reach the state it recorded."""
        run = self.replay(node)
        if run.key() != key:
            run.close()
            raise ReplayDivergedError(
                "replaying the schedule " + format_schedule(node.initial, node.schedule) + " reached a different "
                f"state than recording it did{self.divergence(node, key)}. Code under check keeps state tla-py "
                "doesn't restore (declare it with tla_py.state(...)) or depends on something outside the model "
                "that tla-py doesn't make deterministic (I/O not declared with tla_py.environment(...), a "
                "module-level counter or cache)"
            )
        return run

    def divergence(self, node: _Node, key: object) -> str:
        """Where a replay first leaves its recording: the step, what differs, and the code each task was at."""
        keys = [key]
        current = node.parent
        while current is not None:
            keys.append(current)
            current = self.seen[current].parent
        keys.reverse()
        for length in range(len(node.schedule) + 1):
            run = self.replay_schedule(node.initial, node.schedule[:length])
            try:
                if run.key() == keys[length]:
                    continue
                recorded = keys[length][0] if run.calls else keys[length]  # type: ignore[index]
                parts = _differing_parts(_compact(run.core_key()), recorded, run)
                taken = format_schedule(node.initial, node.schedule[length - 1 : length]).split(SCHEDULE_SEPARATOR)[-1]
                step = "in its initial state" if length == 0 else f", first after step {length} ({taken})"
                return f" {step}: {parts}".replace(" ,", ",")
            finally:
                run.close()
        return ""

    def finish(
        self, outcome: Outcome, message: str = "", trace: list[Step] | None = None, at: _Node | None = None
    ) -> Result:
        silent = tuple(action.name for action in self.model.actions if action.name not in self.stepped)
        depth = max((node.depth for node in self.seen.values()), default=0)
        replay = format_schedule(at.initial, at.schedule) if at is not None else ""
        return Result(
            outcome, message, trace or [], self.generated, len(self.seen), depth, len(self.queue), silent, replay
        )

    def trace_from(self, node: _Node) -> list[Step]:
        steps = [Step(node.label, node.state)]
        current: object = node.parent
        while current is not None:
            parent = self.seen[current]
            steps.append(Step(parent.label, parent.state))
            current = parent.parent
        return steps[::-1]

    def add(self, key: object, node: _Node, run: Run) -> Result | None:
        """Check a new state's invariants; search on from it when every constraint holds, as TLC does."""
        is_inside = self.tracker.in_model() if self.tracker.declarations.constraints else True
        if is_inside:
            self.seen[key] = node
        failure = evaluate_properties(
            self.model, run.state_key(), run.state_key, lambda: None, is_strict_throws=self.is_strict_throws
        )
        if failure:
            return self.finish(failure[0], failure[1], self.trace_from(node), at=node)
        if not is_inside:
            self.outside.add(key)
            return None
        self.tracker.record_state(key, is_initial=node.parent is None)
        self.queue.append(key)
        return None


def check_async(
    model: Model,
    *,
    is_strict_throws: bool,
    should_check_deadlock: bool,
    max_states: int,
    max_tasks: int,
    max_faults: int = 1,
    max_clock_steps: int = 1,
    crashes: bool = False,
    expected: tuple[type[BaseException], ...] = (),
    every_order: bool = False,
) -> Result:
    """Start every async action with every argument list, and resume every task, from every reachable state."""
    environment = environment_of(model.module)
    if environment is not None:
        environment.capture()
    loop = CheckedLoop()
    try:
        with warnings.catch_warnings():
            # A discarded replay drops coroutines the code made to await later; that is no warning about the code.
            warnings.filterwarnings("ignore", "coroutine .* was never awaited", RuntimeWarning)
            return _search(
                _Search(
                    model,
                    loop,
                    max_tasks,
                    is_strict_throws,
                    max_faults,
                    max_clock_steps,
                    crashes,
                    expected,
                    every_order,
                ),
                should_check_deadlock=should_check_deadlock,
                max_states=max_states,
            )
    finally:
        loop.close()
        # Leave the module and its stand-ins as loading found them, so loading it again starts from the same state.
        model.restore(model.initial_states[0])
        if environment is not None:
            environment.restore()


def _outcomes(
    search: _Search, node: _Node, transition: Transition, spare: list[Run]
) -> Iterator[tuple[Transition, Run, Applied | Failed]]:
    """Take a transition once per combination of outcomes at the I/O calls it makes, each on a fresh replay.

    The first run picks the first outcome (the call succeeds) everywhere; each later one changes one
    choice of an earlier run and keeps the choices before it, so every combination is tried once. A run
    of the node nothing has stepped yet (spare) is used before replaying another.
    """
    pending: list[tuple[int, ...]] = [()]
    while pending:
        choices = pending.pop()
        attempt = dataclasses.replace(transition, choices=choices)
        run = spare.pop() if spare else search.replay(node)
        try:
            outcome = run.apply(attempt, is_strict_throws=search.is_strict_throws)
        except BaseException:
            run.close()
            raise
        taken = tuple(choices[index] if index < len(choices) else 0 for index in range(len(run.options)))
        for position in range(len(choices), len(run.options)):
            pending.extend((*taken[:position], other) for other in range(1, run.options[position]))
        yield dataclasses.replace(transition, choices=taken), run, outcome


def _search(search: _Search, *, should_check_deadlock: bool, max_states: int) -> Result:
    model = search.model
    for index in range(len(model.initial_states)):
        node = _Node(None, INITIAL_LABEL, {}, 1, index, ())
        run = search.replay(node)
        try:
            search.generated += 1
            key = run.key()
            if key not in search.seen and key not in search.outside:
                node = _Node(None, INITIAL_LABEL, run.globals(), 1, index, ())
                if failed := search.add(key, node, run):
                    return failed
        finally:
            run.close()

    started = time.monotonic()
    reported = started
    while search.queue:
        if time.monotonic() - reported >= PROGRESS_SECONDS:
            reported = time.monotonic()
            print(
                f"Progress ({reported - started:.0f}s): {search.generated:,} states generated, {len(search.seen):,} "
                f"distinct, {len(search.queue):,} on queue, depth {search.seen[search.queue[0]].depth}.",
                file=sys.stderr,
                flush=True,
            )
        key = search.queue.popleft()
        node = search.seen[key]
        run = search.fresh(node, key)
        transitions = run.enabled()
        spare = [run]
        has_successor = False
        for base, label, action_name in transitions:
            for transition, run, outcome in _outcomes(search, node, base, spare):
                try:
                    if isinstance(outcome, Failed):
                        message = describe_failure(outcome, model)
                        trace = [*search.trace_from(node), Step(label + run.step_note(), {})]
                        result = search.finish(Outcome.EXCEPTION, message, trace)
                        result.replay = format_schedule(node.initial, (*node.schedule, transition))
                        return result
                    if outcome is not Applied.STEPPED:
                        continue
                    run.check_sharing()
                    after_key = run.key()
                    search.generated += 1
                    if after_key == key:
                        continue
                    has_successor = True
                    search.stepped.add(action_name)
                    child = _Node(
                        key,
                        label + run.step_note(),
                        run.globals(),
                        node.depth + 1,
                        node.initial,
                        (*node.schedule, transition),
                    )
                    if after_key not in search.seen and after_key not in search.outside:
                        if failed := search.add(after_key, child, run):
                            return failed
                        if len(search.seen) >= max_states:
                            return search.finish(
                                Outcome.BOUND,
                                f"Stopped after {max_states:,} distinct states; the search is incomplete.",
                            )
                    tracker = search.tracker
                    if tracker.checks_steps:
                        broken = tracker.step_rule_failure(node.state, run.key, after_key)
                        if broken is not None:
                            result = search.finish(
                                Outcome.STEP_RULE, broken[1], [*search.trace_from(node), Step(child.label, child.state)]
                            )
                            result.property_name = broken[0]
                            result.replay = format_schedule(child.initial, child.schedule)
                            return result
                    tracker.record_step(
                        key,
                        after_key,
                        unit=_fair_unit(tracker, base, action_name),
                        label=child.label,
                        transition=transition,
                        is_kept=after_key in search.seen,
                    )
                finally:
                    run.close()
        for unused in spare:
            unused.close()
        if should_check_deadlock and not has_successor:
            return search.finish(Outcome.DEADLOCK, "Deadlock reached.", search.trace_from(node), at=node)
    return _liveness(search)


def _fair_unit(tracker: Tracker, transition: Transition, action_name: str) -> Unit | None:
    """The fair action a transition takes, as the TLA+ translation quantifies its fairness."""
    match transition:
        case Call(action=action, arguments=arguments):
            return tracker.unit("call", action.name, arguments)
        case Start(action=action, arguments=arguments):
            return tracker.unit("start", action.name, arguments)
        case Resume(slot=slot):
            return tracker.unit("resume", action_name, slot)
        case Settle(slot=slot):
            return tracker.unit("settle", action_name, slot)
    return None


def describe_failure(failed: Failed, model: Model) -> str:
    """The message of a reported error; in crash mode it says the model doesn't expect it."""
    described = describe_error(failed.error, model)
    if failed.what == CRASH:
        return f"Crash: {described}, which the model doesn't expect"
    if failed.what == UNRETRIEVED:
        return f"Crash: a task ended with {described}, and nothing awaited it"
    if failed.what == IN_CALLBACK:
        return f"Crash: a callback raised {described}"
    return described


def _compact(core: tuple[object, ...]) -> tuple[object, ...]:
    """A core key as hashes: one per module variable, then one per other part."""
    module, *rest = core
    return (tuple(map(hash, module)), *map(hash, rest))  # type: ignore[call-overload]


def _differing_parts(replayed: object, recorded: object, run: Run) -> str:
    """Name the parts of two compact keys that differ: module variables, tasks (and where each is), stand-ins."""
    names = run.model.state_names
    found: list[str] = []
    replayed_parts = replayed if isinstance(replayed, tuple) else (replayed,)
    recorded_parts = recorded if isinstance(recorded, tuple) else (recorded,)
    if replayed_parts[:1] != recorded_parts[:1] and replayed_parts and recorded_parts:
        module_now, module_then = replayed_parts[0], recorded_parts[0]
        found += [
            f"module state {name}"
            for name, now, then in zip(names, module_now, module_then, strict=False)
            if now != then
        ]
    if replayed_parts[1:3] != recorded_parts[1:3]:
        found += [f"{task.label()} [task {task.number}] at {_where(run, task)}" for task in run.live()]
    if len(replayed_parts) > 3 and replayed_parts[3:] != recorded_parts[3:]:
        found.append("a stand-in's contents or the clock")
    return "; ".join(found) or "the configuration"


def _where(run: Run, task: _Task) -> str:
    frames = run._frames(task)
    if not frames:
        return "its start"
    frame = _frame_of(frames[-1])
    code = _code_of(frames[-1])
    return f"{code.co_filename.rsplit('/', 1)[-1]}:{frame.f_lineno}" if frame and code else "its start"  # type: ignore[union-attr]


def _liveness(search: _Search) -> Result:
    """After the whole state graph is built: the first liveness property a fair behaviour violates."""
    tracker = search.tracker
    found = tracker.find_violation()
    if found is None:
        result = search.finish(Outcome.PASSED)
        result.graph = tracker.graph
        return result
    temporal, path, back_to = found
    trace = tracker.lasso_steps(path, lambda key: search.seen[key].state)
    result = search.finish(Outcome.TEMPORAL, f"Temporal property {temporal.name} was violated.", trace)
    result.lasso = tracker.lasso(path, back_to)
    result.property_name = temporal.name
    result.graph = tracker.graph
    start = search.seen[path[0]]
    result.replay = format_schedule(start.initial, tuple(tracker.transitions(path, back_to)))  # type: ignore[arg-type]
    return result


SCHEDULE_SEPARATOR = "; "


def format_schedule(initial: int, schedule: tuple[Transition, ...]) -> str:
    """Write a schedule as text that --replay reads back: one token per transition."""
    tokens = [f"init {initial}"]
    for transition in schedule:
        match transition:
            case Start(action=action, arguments=arguments) | Call(action=action, arguments=arguments):
                verb = "start" if isinstance(transition, Start) else "call"
                written = f"{verb} {action.name} {action.argument_lists.index(arguments)}"
            case Resume(slot=slot):
                written = f"resume {slot}"
            case Settle(slot=slot):
                written = f"settle {slot}"
            case Tick():
                written = "tick"
            case Fire(index=index):
                written = f"fire {index}"
        if transition.choices:
            written += " !" + ",".join(map(str, transition.choices))
        tokens.append(written)
    return SCHEDULE_SEPARATOR.join(tokens)


def parse_schedule(model: Model, text: str) -> tuple[int, tuple[Transition, ...]]:
    """Read a schedule format_schedule wrote, against the same model."""
    actions = {action.name: action for action in model.actions}
    initial = 0
    transitions: list[Transition] = []
    for raw in text.split(";"):
        token = raw.strip()
        if not token:
            continue
        words, _, picked = token.partition(" !")
        choices = tuple(int(choice) for choice in picked.split(",")) if picked else ()
        verb, *rest = words.split()
        if verb == "init":
            initial = int(rest[0])
        elif verb in ("start", "call"):
            action = actions.get(rest[0])
            if action is None:
                raise ValueError(f"the schedule names {rest[0]}, which is not an action of {model.path.name}")
            arguments = action.argument_lists[int(rest[1])]
            kind = Start if verb == "start" else Call
            transitions.append(kind(action, arguments, choices))
        elif verb == "resume":
            transitions.append(Resume(int(rest[0]), choices))
        elif verb == "settle":
            transitions.append(Settle(int(rest[0]), choices))
        elif verb == "tick":
            transitions.append(Tick(choices))
        elif verb == "fire":
            transitions.append(Fire(int(rest[0]) if rest else 0, choices))
        else:
            raise ValueError(f"can't read {token!r} as a step of a schedule")
    return initial, tuple(transitions)


def replay_labels(
    model: Model, max_tasks: int, initial: int, transitions: list[Transition], *, is_strict_throws: bool
) -> tuple[list[State], Run, CheckedLoop]:
    """Run a schedule on the real Python, returning the module state after each transition.

    The caller closes the returned run and loop. A transition that doesn't step raises ModelBehaviorError.
    """
    loop = CheckedLoop()
    run = Run(model, loop, max_tasks)
    run.reset(initial)
    states = [run.globals()]
    for transition in transitions:
        outcome = run.apply(transition, is_strict_throws=is_strict_throws)
        if outcome is not Applied.STEPPED:
            run.close()
            loop.close()
            raise ModelBehaviorError(f"{transition} gave {outcome} on the real Python")
        states.append(run.globals())
    return states, run, loop

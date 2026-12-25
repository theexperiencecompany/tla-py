"""A live run of async calls: the real coroutines, stepped one at a time in the order a schedule gives.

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
import contextvars
import copy
import ctypes
import enum
import functools
import gc
import inspect
import os
import sys
import sysconfig
import types
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from tla_py import determinism
from tla_py.copying import as_shown
from tla_py.determinism import CLOCK_EPOCH, clock, streams
from tla_py.fingerprint import UnsupportedValueError, fingerprint, fingerprint_each
from tla_py.guard import CALL_ERRORS
from tla_py.loop import CheckedLoop
from tla_py.model import Action, Model, State, package_root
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
from tla_py.schedule import Call, Fire, Resume, Settle, Start, Tick, Transition
from tla_py.task_keys import (
    SHOWN_OF_PRIMITIVES,
    StateWalk,
    awaited_by,
    called_in,
    is_from_asyncio,
    suspended_in,
    wired_to,
)
from tla_py.verdict import ModelBehaviorError, describe_error, is_user_throw

ASYNCIO_DIRECTORY = os.path.dirname(asyncio.__file__)
LIBRARY_DIRECTORIES = tuple({sysconfig.get_paths()["stdlib"], sysconfig.get_paths()["purelib"]})
ASYNCIO_PRIMITIVES = (
    asyncio.Lock,
    asyncio.Event,
    asyncio.Semaphore,
    asyncio.Condition,
    asyncio.Queue,
)
LIST_ITERATOR = type(iter([]))
DICT_ITERATORS = (type(iter({})), type(iter({}.values())), type(iter({}.items())))
SET_ITERATOR = type(iter(set()))
ITERATOR_TYPES = tuple(
    type(iterator)
    for iterator in (
        iter([]),
        iter(()),
        iter(range(0)),
        iter({}),
        iter({}.values()),
        iter({}.items()),
        iter(set()),
    )
)
BAD_YIELD = "got bad yield"
# What tells a task from the others: its slot, or for one the code created its name, the same on every way to a state.
Owner = int | str
# What each task holds of what others can reach, by where it was first met: the part of the state, then the place.
Holdings = dict[Owner, frozenset[object]]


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
    def owner(self) -> Owner:
        return self.name if self.is_child else self.number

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
        keys_names: bool = False,
        shows_all: bool = False,
        counts_open_work: bool = False,
    ) -> None:
        self.model = model
        # Whether a task's name, which says what random numbers it draws, is part of the state.
        self.keys_names = keys_names
        # Whether keys also hold what they otherwise leave out: then a step shows all it changed (footprints.py).
        self.shows_all = shows_all
        # Whether how much of a queue's work is left is part of the state.
        self.counts_open_work = counts_open_work
        self.every_order = every_order
        self.own_code = str(package_root(model.path))
        self.loop = loop
        self.max_tasks = max_tasks
        self.tasks: list[_Task | None] = [None] * max_tasks
        self.children: list[_Task] = []
        self.environment: Environment | None = environment_of(model.module)
        # What every task inherits: code reaches it by name, as it does a module variable.
        self.outer_context = contextvars.copy_context()
        self.keyed_stand_ins = frozenset() if self.environment is None else self.environment.keyed()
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
        # What each task holds of what others can reach, as core_key last saw it.
        self.holdings: Holdings = {}
        # What holds state no key shows though other tasks may reach it, if core_key last saw any.
        self.unseen = ""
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
        # Put on once for the whole schedule, not again at each step.
        with determinism.applied():
            for transition in schedule:
                # A recorded step never failed; a task that ended with its own error did step.
                outcome = run.apply(transition, is_strict_throws=False)
                if outcome is not Applied.STEPPED:
                    run.close()
                    raise ModelBehaviorError(
                        f"replaying a recorded schedule gave {outcome} at {transition}; is it random?"
                    )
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
        """What a key calls a task; empty for a request that has ended, whose slot another may have taken.

        A request goes by its slot, not by how many ran before it: two ways to one state can differ in that.
        """
        found = self._by_task.get(id(task))
        if found is None:
            return "<outside>"
        if found.is_child:
            return found.name
        return "" if task.done() else f"slot {found.number}"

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

    def position(self, transition: Transition) -> tuple[tuple[object, int], ...]:
        """The code, frame by frame, at which the task a transition steps stands; empty when it is in none."""
        task = self.stepping(transition) or self.started()
        frames = [] if task is None else self._frames(task)
        return tuple((_code_of(frame), _frame_of(frame).f_lasti) for frame in frames)  # type: ignore[union-attr]

    def stepping(self, transition: Transition) -> _Task | None:
        """The task a transition steps; None for a new request, a plain call and passing time."""
        return self._task_at(transition.slot) if isinstance(transition, Resume | Settle) else None

    def started(self) -> _Task | None:
        """The task the last transition started or stepped, if it hasn't ended."""
        return None if self.last_slot is None else self._task_at(self.last_slot)

    def runs_unseen_code(self, transition: Transition) -> bool:
        """Whether a transition runs code that may read anything; a Redis command and passing time don't."""
        if isinstance(transition, Settle):
            task = self.stepping(transition)
            pending = None if task is None else self._pending(task)
            return pending is None or pending.point.runs_unseen_code
        return not isinstance(transition, Tick)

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
        what = getattr(timer._callback, "__qualname__", "a timer").replace("._on_timeout", "").lower()  # type: ignore[attr-defined]
        target = self._timed(timer)
        whose = f" [task {target.number}]" if target is not None else ""
        return f"time passes to +{timer.when() - CLOCK_EPOCH:g}s: {what} fires{whose}"

    def _timer_action(self, timer: asyncio.TimerHandle) -> str:
        target = self._timed(timer)
        return TICK_NAME if target is None else target.action.name

    def _timed(self, timer: asyncio.TimerHandle) -> _Task | None:
        """The task a timeout is for."""
        waiting = getattr(getattr(timer._callback, "__self__", None), "_task", None)  # type: ignore[attr-defined]
        return self._by_task.get(id(waiting)) if isinstance(waiting, asyncio.Task) else None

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
        except CALL_ERRORS as error:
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
        return isinstance(error, (SystemExit, *self.expected, *declared))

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

    def _chain(self, task: _Task) -> tuple[list[object], list[object]]:
        """The task's frames, outermost first, and what else it awaits through or in that is no future or I/O call."""
        frames: list[object] = []
        others: list[object] = []
        current: object = task.coroutine
        while (code := _code_of(current)) is not None and code is not IO_CODE:
            frames.append(current)
            current, *held = awaited_by(current)
            others += held
        if code is None and current is not None and not isinstance(current, asyncio.Future):
            others.append(current)
        return frames, others

    def _frames(self, task: _Task) -> list[object]:
        """The task's frames that are not asyncio's own, outermost first."""
        return [frame for frame in self._chain(task)[0] if not _is_asyncio_code(_code_of(frame))]  # type: ignore[arg-type]

    def _pending(self, task: _Task) -> Pending | None:
        """The I/O request a task waits on, if it waits on one, whatever it awaits it through."""
        return getattr(task.task._fut_waiter, "__tla_pending__", None)  # type: ignore[attr-defined]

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
                    # Or asyncio.all_tasks() would still name it in the next replay, on the same loop.
                    asyncio.tasks._unregister_task(task.task)  # type: ignore[attr-defined]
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
        # One copy of every name, so two names that hold one list hold one list in the copy too.
        held = dict(zip(self.model.state_names, self._module_values(), strict=True))
        try:
            with as_shown():
                state: State = copy.deepcopy(held)
        except TypeError as error:
            raise UnkeyableValueError(
                f"module state can't be copied to show it: {error}. Declare it with tla_py.opaque(...) if it never "
                "changes, or tla_py.environment(...) if it does I/O"
            ) from error
        if self.environment is not None:
            state.update(self.environment.show())
        if clock.moment > CLOCK_EPOCH:
            state[TIME_NAME] = f"+{clock.moment - CLOCK_EPOCH:g}s"
        return state

    def _module_values(self) -> list[object]:
        """The module state's values themselves, each lock and asyncio primitive as what it holds."""
        slots = self._waiter_slots()
        values: list[object] = []
        for name in self.model.state_names:
            value = getattr(self.model.module, name)
            if isinstance(value, asyncio.Lock):
                values.append(self._lock_state(value, slots))
            elif isinstance(value, ASYNCIO_PRIMITIVES):
                values.append(self._primitive_state(value, slots))
            else:
                values.append(value)
        return values

    def core_key(self) -> tuple[object, ...]:
        """Everything that decides what this configuration does next, except how many calls each action has left.

        In parts: each module variable, each task slot, the tasks the code created, each stand-in and last what every
        task inherits, the rest.
        """
        # Module state and the tasks are keyed in one walk, so a list a task's local and state both hold is one list.
        walk = StateWalk(
            self._hook,
            self.task_name,
            self._frame_contents,
            self.outer_context,
            shows_all=self.shows_all,
            counts_open_work=self.counts_open_work,
        )
        inherited = walk.key(self.outer_context)
        module = self._module_keys(walk)
        tasks = tuple(self._slot_key(slot, task, walk) for slot, task in enumerate(self.tasks, start=1))
        # By name, not in the order they were created, as the walk numbers what it meets.
        unfinished = sorted((child for child in self.children if not child.task.done()), key=lambda child: child.name)
        children = tuple((child.name, self._slot_key(child.name, child, walk)) for child in unfinished)
        stand_ins = () if self.environment is None else self._stand_in_keys(self.environment, walk)
        stand_ins += (inherited,)
        walk.begin("later")
        later = self._keyed(self._called_later(), "a call the loop makes later", walk)
        module, tasks, children, later = walk.resolve((module, tasks, children, later))  # type: ignore[misc]
        self.unseen = walk.unseen
        self.holdings = {owner: frozenset(held) for owner, held in walk.holdings.items()}
        moment = (self.clock_steps_left, clock.moment) if self.loop.timers() or self.environment else ()
        drawn = streams.positions()
        # The next task of an action draws from a stream named by how many ran before it.
        draws = (drawn, streams.ticks, tuple(sorted(self.runs.items()))) if drawn else ()
        names = tuple(task.name for task in self.live()) if self.keys_names else ()
        more: tuple[object, ...] = ()
        if self.shows_all:
            more = (frozenset(self.holdings.items()), self.unkeyed(with_names=False))
        return (module, tasks, children, stand_ins, (self.faults_left, moment, draws, names, later, more))

    def _module_keys(self, walk: StateWalk) -> tuple[object, ...]:
        """Each module variable's contents, with what the state shown for a lock or a queue leaves out."""
        held = [getattr(self.model.module, name) for name in self.model.state_names]
        primitives = {index: value for index, value in enumerate(held) if isinstance(value, ASYNCIO_PRIMITIVES)}
        for value in primitives.values() if self.shows_all else ():
            walk.hold(value)
        keys = [walk.key(value) for value in self._module_values()]
        for index, value in primitives.items():
            keys[index] = (keys[index], walk.beside_its_state(value))
        return tuple(keys)

    def _stand_in_keys(self, environment: Environment, walk: StateWalk) -> tuple[object, ...]:
        """Each stand-in's contents; with shows_all, those of a plain object as the state's own objects are keyed."""
        keys: list[object] = []
        for index, stand_in in enumerate(environment.stand_ins):
            contents = getattr(stand_in, "contents", None) if self.shows_all else None
            if contents is None:
                keys.append(stand_in.key())
                continue
            inner = StateWalk(self._hook, self.task_name, self._frame_contents, self.outer_context, shows_all=True)
            # A copy, as a list, dict or set declared with tla_py.state(...) is itself keyed by its name alone.
            held = copy.copy(contents())
            keys.append(inner.key(held))
            # Less the copy, which is another one each time.
            places = {address: place for address, place in inner.places().items() if address != id(held)}
            walk.hold_parts_of(f"stand-in {index}", places)
            walk.unseen = walk.unseen or inner.unseen
        return tuple(keys)

    def state_key(self) -> object:
        """What a rule can read and so must not change: module state, the stand-ins and the calls made."""
        walk = StateWalk(self._hook, self.task_name, self._frame_contents)
        module = walk.resolve(tuple(walk.key(value) for value in self._module_values()))
        environment = () if self.environment is None else self.environment.key()
        return (module, environment, clock.moment, tuple(sorted(self.calls.items())))

    def key(self) -> object:
        """Everything that decides what this configuration does next, as a fingerprint the search stores.

        A framework's state is large, so each part is hashed, as TLC stores a fingerprint of each state; each
        module variable keeps its own hash, so a replay that comes out different can name the variable.
        """
        return (*_compact(self.core_key()), tuple(sorted(self.calls.items())))

    def goes_by_the_loop(self) -> bool:
        """Whether more than each task's own state decides what may run next: a timer, or asyncio's order of tasks."""
        return bool(self.loop.timers()) or not all(self._runs_own_code(task) for task in self.live())

    def has_drawn(self) -> bool:
        """Whether the code drew a random number."""
        return bool(streams.positions())

    def unkeyed(self, *, with_names: bool) -> object:
        """What the key leaves out, as two runs almost never differ in it, though a later step may depend on it.

        The order asyncio would run library tasks in, when each timer is due, and, with_names, how many tasks ran
        and in which order: random streams and the numbers of the tasks the code creates come from that.
        """
        position = {id(handle): index for index, handle in enumerate(self.loop._ready)}  # type: ignore[attr-defined]
        library = [
            (position[id(handle)], task.number)
            for task in self.live()
            if (handle := self.loop.ready_handle(task.task)) is not None and not self._runs_own_code(task)
        ]
        order = tuple(number for _, number in sorted(library))
        waiters = self._waiter_slots()
        sleeps = tuple(sorted((when, waiters.get(id(future), 0)) for when, future in self.loop.sleeps()))
        timers = tuple(
            (timer.when(), None if (task := self._timed(timer)) is None else task.number)
            for timer in self.loop.timers()
        )
        if not with_names:
            return (order, sleeps, timers)
        created = tuple((task.name, task.task.order) for task in self.live())  # type: ignore[attr-defined]
        children = tuple(child.name for child in self.children)
        return (order, sleeps, timers, created, children, self.loop.created, tuple(sorted(self.runs.items())))

    def _hook(self, item: object) -> object | None:
        return _value_hook(item, self.model, self.environment)

    def _slot_key(self, owner: Owner, task: _Task | None, walk: StateWalk) -> object:
        walk.begin(owner)
        return None if task is None else (task.action.name, fingerprint(task.arguments), self._task_key(task, walk))

    def _task_key(self, task: _Task, walk: StateWalk) -> tuple[object, ...]:
        frames, others = self._chain(task)
        key: tuple[object, ...] = tuple(
            (
                _code_of(frame).co_filename,  # type: ignore[union-attr]
                _code_of(frame).co_qualname,  # type: ignore[union-attr]
                _frame_of(frame).f_lasti,  # type: ignore[union-attr]
                *self._frame_contents(frame, walk),
            )
            for frame in frames
        )
        key += tuple(self._keyed(item, f"what {task.label()} awaits", walk) for item in others)
        # Less asyncio's own, which tell whoever waits for the task: its key names the task, and says how it ended.
        if called := tuple(call for call in wired_to(task.task) if not is_from_asyncio(call[0])):  # type: ignore[index]
            key += (("then", self._keyed(called, f"what runs once {task.label()} is done", walk)),)
        key += (walk.key(task.task.get_context()), walk.given_to(task.task))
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

    def _frame_contents(self, frame: object, walk: StateWalk) -> tuple[object, ...]:
        """Key a frame's locals, its evaluation stack, and the exception its except clause handles."""
        values, stack, handled = _frame_parts(frame)
        code = _code_of(frame)
        if code is IO_CODE:
            return (self._call_key(values, walk),)
        where = f"{code.co_qualname} ({code.co_filename.rsplit('/', 1)[-1]}:{_frame_of(frame).f_lineno})"  # type: ignore[union-attr]
        named = self._named_primitives() if _is_asyncio_code(code) else {}  # type: ignore[arg-type]
        locals_key = tuple(
            (name, named.get(id(value)) or self._keyed(value, f"local {name} in {where}", walk))
            for name, value in values.items()
        )
        handled_key = None if handled is None else self._keyed(handled, f"the exception {where} handles", walk)
        awaited = suspended_in(frame)
        return locals_key, tuple(self._stack_key(item, awaited, where, walk) for item in stack), handled_key

    def _call_key(self, values: dict[str, object], walk: StateWalk) -> object:
        """Key an I/O call that something other than a task holds: what it asks, and the answer once there is one."""
        point, pending = values["point"], values.get("pending")
        asked = (point.name, values["arguments"], values["keywords"])  # type: ignore[attr-defined]
        answer = () if pending is None else (pending.is_settled, pending.result, pending.error)  # type: ignore[attr-defined]
        return self._keyed((*asked, *answer), f"a call of {point.name}", walk)  # type: ignore[attr-defined]

    def _called_later(self) -> tuple[object, ...]:
        """When and with what the loop calls what code gave it; asyncio's own timers are in the frames that wait."""
        return tuple(
            (timer.when(), timer._args, *called_in(timer._callback, timer._context))  # type: ignore[attr-defined]
            for timer in self.loop.timers()
            if not is_from_asyncio(timer._callback)  # type: ignore[attr-defined]
        )

    def _named_primitives(self) -> dict[int, object]:
        """The asyncio primitives that are module variables, whose key says what they hold and who waits, by address."""
        values = ((name, getattr(self.model.module, name)) for name in self.model.state_names)
        return {id(value): ("variable", name) for name, value in values if isinstance(value, ASYNCIO_PRIMITIVES)}

    def _stack_key(self, item: object, awaited: object, where: str, walk: StateWalk) -> object:
        if item is awaited:
            return ("awaiting",)
        lock = item.__self__ if isinstance(item, types.MethodType) else item
        if isinstance(lock, asyncio.Lock):
            # What async with will release: a method of the lock, or since Python 3.14 the lock beside a function.
            name = self._named_primitives().get(id(lock))
            if name is not None or lock is not item:
                walk.hold(lock)
                return ("lock-exit", name)
        if isinstance(item, ITERATOR_TYPES):
            return ("iterator", self._keyed(_iterator_parts(item), f"a loop's iterator in {where}", walk))
        return self._keyed(item, f"a value on the stack of {where}", walk)


TICK_NAME = "<clock>"
# What key() has for a slot with no task in it.
EMPTY_SLOT = hash(None)
MAX_CLOSE_ATTEMPTS = 1_000
CRASH = "crash"
UNRETRIEVED = "unretrieved"
IN_CALLBACK = "callback"


def _refuse(error: BaseException | None, task: _Task | None) -> None:
    """Raise a tla-py refusal a task ended with (a declaration it can't honour); the code's own errors pass."""
    if error is None or isinstance(error, Exception | asyncio.CancelledError | GeneratorExit | SystemExit):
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


def _is_asyncio_code(code: types.CodeType) -> bool:
    return code.co_filename.startswith(ASYNCIO_DIRECTORY)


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
    names = (*code.co_varnames, *code.co_cellvars, *code.co_freevars)
    values = {name: values[name] for name in names if name in values}
    return values, stack, handled


def key_of(state: State, model: Model) -> object:
    """Key module state, as Run.globals() or TLC's decoded trace gives it."""
    return fingerprint_each([state[name] for name in model.state_names], lambda item: _value_hook(item, model, None))


def _iterator_parts(iterator: object) -> tuple[object, ...]:
    """What a loop's iterator remembers, as the TLA+ heap iterator holds it (objects.IterOf).

    Over a list: the list itself and the position, so an append another task makes is seen. Over a dict or a
    set: that, its size when the loop began and what is to come. Over anything else: the items to come.
    """
    if type(iterator) is LIST_ITERATOR:
        reduced = iterator.__reduce__()  # type: ignore[attr-defined]
        return ("list", reduced[1][0], reduced[2]) if len(reduced) > 2 else ("used up",)
    if type(iterator) is SET_ITERATOR or type(iterator) in DICT_ITERATORS:
        walked = [item for item in gc.get_referents(iterator) if isinstance(item, dict | set | frozenset)]
        if not walked:
            return ("used up",)
        # dictiterobject and setiterobject: the object header, what is walked, then its size when the loop began.
        size = ctypes.c_ssize_t.from_address(id(iterator) + object.__basicsize__ + ctypes.sizeof(ctypes.c_void_p))
        kind = "dict" if isinstance(walked[0], dict) else "set"
        if len(walked[0]) != size.value:
            # The next step raises RuntimeError, and what is to come can't be read (reading it raises too).
            return (kind, walked[0], size.value, "changed size")
        if kind == "set":
            return (kind, walked[0], size.value, tuple(_remaining(iterator)))
        try:
            return ("dict", walked[0], size.value, tuple(_remaining(iterator)))
        except RuntimeError:
            # Keys were deleted and added at one size: a later step raises, after the keys its position reaches.
            return ("dict", walked[0], size.value, "keys changed", _dict_iterator_position(iterator))
    return ("items", tuple(_remaining(iterator)))


def _dict_iterator_position(iterator: object) -> tuple[int, int]:
    """A dict iterator's di_pos and len: the slot it reads next and how many keys it still expects."""
    start = id(iterator) + object.__basicsize__ + 2 * ctypes.sizeof(ctypes.c_void_p)
    position = ctypes.c_ssize_t.from_address(start).value
    expected = ctypes.c_ssize_t.from_address(start + 2 * ctypes.sizeof(ctypes.c_void_p)).value
    return position, expected


def _remaining(iterator: object) -> list[object]:
    reduced = iterator.__reduce__()  # type: ignore[attr-defined]
    items = list(reduced[1][0])
    return items[reduced[2] :] if len(reduced) > 2 else items


def _value_hook(item: object, model: Model, environment: Environment | None) -> object | None:
    if environment is not None and (declared := environment.key_object(item)) is not None:
        return declared
    if isinstance(item, BaseException):
        user = is_user_throw(item, model) if item.__traceback__ else True
        return ("exception", type(item).__name__, str(item), user, is_injected(item))
    if isinstance(item, asyncio.Lock) and not item._waiters and vars(item).keys() <= SHOWN_OF_PRIMITIVES:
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
    """A core key as hashes: one per module variable, task slot, stand-in and created task, one for the rest."""
    module, tasks, children, stand_ins, rest = core
    each = (tuple(map(hash, part)) for part in (module, tasks, stand_ins))  # type: ignore[call-overload]
    return (*each, tuple((name, hash(key)) for name, key in children), hash(rest))  # type: ignore[attr-defined]


def differing_parts(run: Run, recorded: tuple[object, ...]) -> str:
    """Name the parts of a run's key that differ from a recorded one: module variables, tasks, stand-ins."""
    module, tasks, stand_ins, children, rest, _calls = zip(run.key(), recorded, strict=True)  # type: ignore[arg-type]
    names = run.model.state_names
    found = [f"module state {name}" for name, now, then in zip(names, *module, strict=True) if now != then]
    if tasks[0] != tasks[1] or children[0] != children[1]:
        found += [f"{task.label()} [task {task.number}] at {_where(run, task)}" for task in run.live()]
    if stand_ins[0] != stand_ins[1] or rest[0] != rest[1]:
        found.append("a stand-in's contents, the clock or a random stream")
    return "; ".join(found) or "the configuration"


def _where(run: Run, task: _Task) -> str:
    frames = run._frames(task)
    if not frames:
        return "its start"
    frame = _frame_of(frames[-1])
    code = _code_of(frames[-1])
    return f"{code.co_filename.rsplit('/', 1)[-1]}:{frame.f_lineno}" if frame and code else "its start"  # type: ignore[union-attr]

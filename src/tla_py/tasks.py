"""Breadth-first search over the interleavings of async calls, running the real coroutines.

A suspended coroutine can't be copied, so a state is reached by replaying its schedule:
restore an initial state, then start and resume the real coroutines in the recorded
order. Python is deterministic given the schedule, so the replay rebuilds the same
objects, including what a task's locals share with module state. The search key is read
from the live coroutines: each frame's resume point, its locals, and the values on its
evaluation stack (a for loop's iterator, an operand evaluated before an await), so two
schedules that reach the same configuration are searched once.
"""

import asyncio
import contextlib
import copy
import ctypes
import dataclasses
import enum
import functools
import gc
import os
import sys
import traceback
import types
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from tla_py.fingerprint import UnsupportedValueError, fingerprint
from tla_py.liveness import Tracker, Unit
from tla_py.model import Action, Model, State
from tla_py.realcode import (
    CLOCK_EPOCH,
    IO_CODE,
    MAX_CALLS_ATTRIBUTE,
    Environment,
    Pending,
    clock,
    environment_of,
    is_injected,
)
from tla_py.realcode import step as io_step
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

SLEEP_CODE = asyncio.sleep.__code__
LOCK_ENTER_CODE = asyncio.Lock.__aenter__.__code__
ASYNCIO_DIRECTORY = asyncio.__file__.rsplit("/", 1)[0]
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


ASYNCIO_DIRECTORY = os.path.dirname(asyncio.__file__)


def _refuse_asyncio_complaint(task: "_Task", error: Exception) -> None:
    """asyncio's own RuntimeError (asyncio.timeout outside a task, a loop it can't find) means tla-py's scheduler
    can't run this await; it is not an error of the code under check, so the check must stop and say so."""
    frames = list(traceback.walk_tb(error.__traceback__))
    if (
        not frames
        or not isinstance(error, RuntimeError)
        or not frames[-1][0].f_code.co_filename.startswith(ASYNCIO_DIRECTORY)
    ):
        return
    outside = [frame for frame, _line in frames if not frame.f_code.co_filename.startswith(ASYNCIO_DIRECTORY)]
    where = f"{outside[-1].f_code.co_filename.rsplit('/', 1)[-1]}:{outside[-1].f_lineno}" if outside else "?"
    raise UnschedulableAwaitError(
        f"{task.action.name} awaits at {where} something that must run inside an asyncio task ({error}); "
        "tla-py doesn't schedule asyncio.timeout, asyncio.wait_for with a timeout, or other awaits bound to a task"
    ) from error


class UnschedulableAwaitError(Exception):
    """A task awaits something other than asyncio.sleep, an asyncio.Lock, a declared I/O call, or a coroutine."""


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


Transition = Start | Resume | Call | Settle | Tick


class Applied(enum.Enum):
    STEPPED = "stepped"
    DISABLED = "disabled"
    REJECTED = "rejected"


@dataclass(frozen=True)
class Failed:
    """A transition raised an error the check reports: an interpreter error, or any error under --strict-throws."""

    error: Exception


@dataclass
class _Task:
    action: Action
    arguments: tuple[object, ...]
    coroutine: types.CoroutineType
    awaited: object = None

    def label(self) -> str:
        return self.action.label(self.arguments)


def task_label(call_label: str, slot: int, *, is_resume: bool) -> str:
    """Name a task step the same way for both engines."""
    return f"{call_label}{' resumes' if is_resume else ''} [task {slot}]"


class Run:
    """A live configuration: module state plus the suspended tasks, rebuilt from a schedule."""

    def __init__(
        self,
        model: Model,
        loop: asyncio.AbstractEventLoop,
        max_tasks: int,
        *,
        max_faults: int = 1,
        max_clock_steps: int = 1,
    ) -> None:
        self.model = model
        self.loop = loop
        self.tasks: list[_Task | None] = [None] * max_tasks
        self.environment: Environment | None = environment_of(model.module)
        self.faults_left = max_faults
        self.clock_steps_left = max_clock_steps
        self.calls: dict[str, int] = {}
        # What the last transition did at its I/O calls: the outcomes it could pick at each, and its trace notes.
        self.options: tuple[int, ...] = ()
        self.notes: list[str] = []
        self.last_slot: int | None = None

    @classmethod
    def replay(
        cls,
        model: Model,
        loop: asyncio.AbstractEventLoop,
        max_tasks: int,
        initial: int,
        schedule: tuple[Transition, ...],
        *,
        max_faults: int = 1,
        max_clock_steps: int = 1,
    ) -> "Run":
        """Rebuild the configuration a schedule reaches; every step of it was a real step when it was recorded."""
        run = cls(model, loop, max_tasks, max_faults=max_faults, max_clock_steps=max_clock_steps)
        run.reset(initial)
        for transition in schedule:
            # A recorded step never failed; a task that ended with its own error did step.
            outcome = run.apply(transition, is_strict_throws=False)
            if outcome is not Applied.STEPPED:
                run.close()
                raise ModelBehaviorError(f"replaying a recorded schedule gave {outcome} at {transition}; is it random?")
        return run

    def reset(self, initial: int) -> None:
        """Bind the initial state: the module's, and every stand-in's."""
        self.model.restore(self.model.initial_states[initial])
        if self.environment is not None:
            self.environment.restore()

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
        for index, task in enumerate(self.tasks):
            if task is not None and isinstance(task.awaited, Pending) and not task.awaited.is_settled:
                transitions.append((Settle(index + 1), settle_label(index + 1), task.action.name))
            if task is not None and self._is_runnable(task):
                label = task_label(task.label(), index + 1, is_resume=True)
                transitions.append((Resume(index + 1), label, task.action.name))
        if self.environment is not None and self.clock_steps_left > 0:
            deadline = self.environment.next_deadline()
            if deadline is not None:
                transitions.append((Tick(), f"time passes to +{deadline - CLOCK_EPOCH:g}s", TICK_NAME))
        return transitions

    def _calls_left(self, action: Action) -> int | None:
        limit = getattr(action.function, MAX_CALLS_ATTRIBUTE, None)
        return None if limit is None else limit - self.calls.get(action.name, 0)

    def apply(self, transition: Transition, *, is_strict_throws: bool) -> Applied | Failed:
        """Take one transition; REJECTED is a sync call that raised its own error, which is not a step."""
        self.notes = []
        self.options = ()
        self.last_slot = None
        if self.environment is None:
            return self._apply(transition, is_strict_throws=is_strict_throws, faulted=lambda: False)
        counted = isinstance(transition, Start | Call) and self._calls_left(transition.action) is not None
        # A started task always counts; a sync call counts only when it changed something, as only then it steps.
        before = self.core_key() if counted and isinstance(transition, Call) else None
        with (
            io_step(self.environment, transition.choices, self.faults_left) as context,
            clock.applied(),
        ):
            outcome = self._apply(transition, is_strict_throws=is_strict_throws, faulted=lambda: context.faulted)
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
                try:
                    action.call(copy.deepcopy(arguments))
                except Exception as error:
                    if is_injected(error) or faulted():
                        # A failed I/O call doesn't undo what the call wrote before it.
                        self.notes.append(f"the call ended with {type(error).__name__}")
                        return Applied.STEPPED
                    if is_strict_throws or not is_user_throw(error, self.model):
                        return Failed(error)
                    return Applied.REJECTED
                return Applied.STEPPED
            case Start(action=action, arguments=arguments):
                slot = next((index for index, task in enumerate(self.tasks) if task is None), None)
                if slot is None:
                    return Applied.DISABLED
                coroutine = action.call(copy.deepcopy(arguments))
                if not isinstance(coroutine, types.CoroutineType):
                    raise ModelBehaviorError(f"{action.name} is async but its call returned no coroutine")
                task = _Task(action, copy.deepcopy(arguments), coroutine)
                self.tasks[slot] = task
                self.last_slot = slot + 1
                return self._advance(slot, task, is_strict_throws=is_strict_throws)
            case Resume(slot=slot):
                task = self.tasks[slot - 1]
                if task is None or not self._is_runnable(task):
                    return Applied.DISABLED
                awaited = task.awaited
                if isinstance(awaited, asyncio.Future) and not awaited.done():
                    # asyncio.sleep with a positive delay waits on a timer future; time is not modelled.
                    awaited.set_result(None)
                self.last_slot = slot
                return self._advance(slot - 1, task, is_strict_throws=is_strict_throws)
            case Settle(slot=slot):
                task = self.tasks[slot - 1]
                if task is None or not isinstance(task.awaited, Pending) or task.awaited.is_settled:
                    return Applied.DISABLED
                task.awaited.settle()
                return Applied.STEPPED
            case Tick():
                deadline = None if self.environment is None else self.environment.next_deadline()
                if deadline is None or self.clock_steps_left == 0:
                    return Applied.DISABLED
                clock.advance_to(deadline)
                self.clock_steps_left -= 1
                return Applied.STEPPED
        raise TypeError(f"not a transition: {transition!r}")

    def _advance(self, index: int, task: _Task, *, is_strict_throws: bool) -> Applied | Failed:
        asyncio.events._set_running_loop(self.loop)
        try:
            task.awaited = task.coroutine.send(None)
        except StopIteration:
            self.tasks[index] = None
            return Applied.STEPPED
        except Exception as error:
            self.tasks[index] = None
            _refuse_asyncio_complaint(task, error)
            if is_injected(error):
                self.notes.append(f"the task ended with the injected {type(error).__name__}")
                return Applied.STEPPED
            if is_strict_throws or not is_user_throw(error, self.model):
                return Failed(error)
            if self.environment is not None:
                self.notes.append(f"the task ended with {type(error).__name__}")
            return Applied.STEPPED
        finally:
            asyncio.events._set_running_loop(None)
        self._leaf(task)
        return Applied.STEPPED

    def step_note(self) -> str:
        """What the last transition did at I/O calls, and the I/O call its task now waits on, for its trace label."""
        parts = list(self.notes)
        task = None if self.last_slot is None else self.tasks[self.last_slot - 1]
        if task is not None and isinstance(task.awaited, Pending) and not task.awaited.is_settled:
            parts.append(f"waits on {task.awaited.description()}")
        return f": {'; '.join(parts)}" if parts else ""

    def _chain(self, task: _Task) -> tuple[list[types.CoroutineType], object]:
        """The task's frames, outermost first, and what the innermost one awaits."""
        frames = []
        current: object = task.coroutine
        while isinstance(current, types.CoroutineType) and not _is_leaf_code(current.cr_code):
            frames.append(current)
            current = current.cr_await
        return frames, current

    def _frames(self, task: _Task) -> list[types.CoroutineType]:
        return self._chain(task)[0]

    def _leaf(self, task: _Task) -> str:
        """Say what a suspended task waits for: a sleep, a lock or an I/O call; anything else can't be scheduled."""
        frames, leaf = self._chain(task)
        if isinstance(leaf, types.CoroutineType) and leaf.cr_code is SLEEP_CODE:
            return "sleep"
        if isinstance(leaf, types.CoroutineType) and leaf.cr_code is LOCK_ENTER_CODE:
            return "lock"
        if isinstance(leaf, types.CoroutineType) and leaf.cr_code is IO_CODE:
            return "io"
        frame = frames[-1].cr_frame
        where = f"{frame.f_code.co_filename.rsplit('/', 1)[-1]}:{frame.f_lineno}"
        raise UnschedulableAwaitError(
            f"{task.action.name} awaits {leaf!r} at {where}; tla-py schedules asyncio.sleep, async with on a "
            "module-level asyncio.Lock, coroutines, and I/O calls declared with tla_py.realcode(...)"
        )

    def _is_runnable(self, task: _Task) -> bool:
        leaf = self._leaf(task)
        if leaf == "lock":
            return isinstance(task.awaited, asyncio.Future) and task.awaited.done()
        if leaf == "io":
            return isinstance(task.awaited, Pending) and task.awaited.is_settled
        return True

    def close(self) -> None:
        """Close the suspended coroutines before the objects they reference are dropped.

        Closing runs a task's finally blocks against the state of this discarded replay; the next replay
        restores state first. Cancellation is not part of what tla-py checks, so an error a task raises
        while it is closed is not a finding.
        """
        cleanup = contextlib.nullcontext() if self.environment is None else io_step(self.environment, (), 0)
        asyncio.events._set_running_loop(self.loop)
        try:
            # Inside a step with no faults left, so cleanup such as a pipeline giving back its connection runs.
            with cleanup:
                for task in self.tasks:
                    if task is not None:
                        _finish_closing(task.coroutine)
        finally:
            asyncio.events._set_running_loop(None)
        self.tasks = [None] * len(self.tasks)

    # ------------------------------------------------------------------- state

    def _waiter_slots(self) -> dict[int, int]:
        return {
            id(task.awaited): index + 1
            for index, task in enumerate(self.tasks)
            if task is not None and isinstance(task.awaited, asyncio.Future)
        }

    def _lock_state(self, lock: asyncio.Lock, slots: dict[int, int]) -> LockState:
        waiters = list(lock._waiters or ())
        return LockState(
            locked=lock._locked,
            waiters=tuple(slots[id(waiter)] for waiter in waiters),
            woken=bool(waiters) and waiters[0].done(),
        )

    def globals(self) -> State:
        """The module state as values, each lock as a LockState; then each stand-in's contents and the time."""
        slots = self._waiter_slots()
        state: State = {}
        for name in self.model.state_names:
            value = getattr(self.model.module, name)
            state[name] = self._lock_state(value, slots) if isinstance(value, asyncio.Lock) else copy.deepcopy(value)
        if self.environment is not None:
            state.update(self.environment.show())
            if clock.elapsed():
                state[TIME_NAME] = f"+{clock.elapsed():g}s"
        return state

    def core_key(self) -> object:
        """Everything that decides what this configuration does next, except how many calls each action has left."""
        tasks = tuple(
            None if task is None else (task.action.name, fingerprint(task.arguments), self._task_key(task))
            for task in self.tasks
        )
        module_key = key_of(self.globals(), self.model, self.environment)
        if self.environment is None:
            return (module_key, tasks)
        environment_key = (self.environment.key(), self.faults_left, self.clock_steps_left, clock.now())
        return (module_key, tasks, environment_key)

    def key(self) -> object:
        """Everything that decides what this configuration does next."""
        if not self.calls:
            return self.core_key()
        return (self.core_key(), tuple(sorted(self.calls.items())))

    def _task_key(self, task: _Task) -> tuple[object, ...]:
        frames = self._frames(task)
        key: tuple[object, ...] = tuple(
            (frame.cr_code.co_filename, frame.cr_code.co_qualname, frame.cr_frame.f_lasti, *self._frame_contents(frame))
            for frame in frames
        )
        if isinstance(task.awaited, Pending):
            pending = task.awaited
            request = (pending.arguments, pending.keywords, pending.is_settled, pending.result, pending.error)
            key += (("io", pending.point.name, self._keyed(request, f"the request {pending.description()}")),)
        return key

    def _keyed(self, value: object, what: str) -> object:
        try:
            return _value_key(value, self.model, self.environment)
        except (UnsupportedValueError, RecursionError) as error:
            raise UnkeyableValueError(
                f"a suspended task holds {what}, and {error}. Declare the object with tla_py.state(...) if it "
                "holds state, tla_py.opaque(...) if it never changes, or tla_py.realcode(...) if it does I/O"
            ) from error

    def _frame_contents(self, frame: types.CoroutineType) -> tuple[object, object, object]:
        """Key a frame's locals, its evaluation stack, and the exception its except clause handles."""
        values, stack, handled = _frame_parts(frame)
        where = (
            f"{frame.cr_code.co_qualname} ({frame.cr_code.co_filename.rsplit('/', 1)[-1]}:{frame.cr_frame.f_lineno})"
        )
        locals_key = tuple((name, self._keyed(value, f"local {name} in {where}")) for name, value in values.items())
        handled_key = None if handled is None else self._keyed(handled, f"the exception {where} handles")
        return locals_key, tuple(self._stack_key(item, where) for item in stack), handled_key

    def _stack_key(self, item: object, where: str) -> object:
        if isinstance(item, types.CoroutineType | types.GeneratorType | asyncio.Future):
            return ("awaiting",)
        if isinstance(item, types.MethodType) and isinstance(item.__self__, asyncio.Lock):
            return ("lock-exit",)
        if isinstance(item, ITERATOR_TYPES):
            return ("iterator", self._keyed(tuple(_remaining(item)), f"a loop's iterator in {where}"))
        return self._keyed(item, f"a value on the stack of {where}")

    def check_sharing(self) -> None:
        """Fail when a suspended task holds a mutable object that state or another task also holds."""
        owned = self.environment.owns if self.environment is not None else _owns_nothing
        owners: dict[int, str] = {}
        for name in self.model.state_names:
            for found in _mutables(getattr(self.model.module, name), owned):
                owners[id(found)] = f"module state {name}"
        for index, task in enumerate(self.tasks):
            if task is None:
                continue
            for frame in self._frames(task):
                code = frame.cr_code
                values, stack, _handled = _frame_parts(frame)
                held = [(f"local {name}", value) for name, value in values.items()]
                held += [("a value on its stack", item) for item in stack if _is_plain(item)]
                for what, value in held:
                    for found in _mutables(value, owned):
                        owner = owners.get(id(found))
                        if owner is not None and owner != f"task {index + 1}":
                            raise SharedStateError(
                                f"{code.co_qualname} holds {what} across the await at "
                                f"{code.co_filename.rsplit('/', 1)[-1]}:{frame.cr_frame.f_lineno}, and {owner} holds "
                                f"the same {type(found).__name__}. tla-py models values, so another task's change to "
                                "it would go unseen: copy it (list(...), dict(...)) before the await, or declare a "
                                "shared object with tla_py.state(...) or tla_py.opaque(...)"
                            )
                        owners[id(found)] = f"task {index + 1}"


TICK_NAME = "<clock>"
MAX_CLOSE_ATTEMPTS = 1_000


def _finish_closing(coroutine: types.CoroutineType) -> None:
    """Close a coroutine for good, even one whose finally block awaits.

    close() alone gives up when a finally block awaits again, leaving the coroutine suspended; the
    garbage collector would later run the rest of its finally blocks against whatever state is live then.
    """
    for _ in range(MAX_CLOSE_ATTEMPTS):
        if coroutine.cr_frame is None:
            return
        try:
            coroutine.throw(GeneratorExit)
        except (GeneratorExit, StopIteration):
            return
        except Exception:
            # An error raised while unwinding ends the coroutine; cancellation is not something tla-py checks.
            return
    raise ModelBehaviorError(f"{coroutine.__qualname__} keeps awaiting while it is being closed")


def settle_label(slot: int) -> str:
    """Name the step that answers a task's I/O request; its note says what the answer was."""
    return f"I/O answers [task {slot}]"


TIME_NAME = "time"


def _owns_nothing(_value: object) -> bool:
    return False


def _is_leaf_code(code: types.CodeType) -> bool:
    return code is IO_CODE or code.co_filename.startswith(ASYNCIO_DIRECTORY)


def _frame_parts(frame: types.CoroutineType) -> tuple[dict[str, object], list[object], object]:
    """Split a suspended frame into its bound locals, its evaluation stack, and its handled exception.

    gc.get_referents visits the frame's code object, then every non-empty local slot in order
    (a captured variable's slot always holds its cell), then the stack, then the handled exception.
    """
    code = frame.cr_code
    values = dict(frame.cr_frame.f_locals)
    cells = set(code.co_cellvars)
    slots = sum(1 for name in code.co_varnames if name in cells or name in values)
    slots += sum(1 for name in code.co_cellvars if name not in code.co_varnames) + len(code.co_freevars)
    referents = gc.get_referents(frame)
    start = next(index for index, item in enumerate(referents) if item is code) + 1 + slots
    stack = referents[start:]
    handled: object = None
    if ctypes.c_void_p.from_address(id(frame) + _exception_slot_offset()).value is not None:
        handled = stack.pop()
    values = {name: value for name, value in values.items() if name not in code.co_freevars}
    return values, stack, handled


def key_of(state: State, model: Model, environment: Environment | None = None) -> object:
    """Key module state, as Run.globals() or TLC's decoded trace gives it."""
    return tuple(_value_key(state[name], model, environment) for name in model.state_names)


def _is_plain(item: object) -> bool:
    if isinstance(item, types.CoroutineType | types.GeneratorType | asyncio.Future):
        return False
    return not (isinstance(item, types.MethodType) and isinstance(item.__self__, asyncio.Lock))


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
        if id(current) in visited or isinstance(current, asyncio.Lock) or owned(current):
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


def _value_key(value: object, model: Model, environment: Environment | None = None) -> object:
    def hook(item: object) -> object | None:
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
            return ("method", item.__func__.__qualname__, fingerprint(item.__self__, hook))
        return None

    return fingerprint(value, hook)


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
    loop: asyncio.AbstractEventLoop
    max_tasks: int
    is_strict_throws: bool
    max_faults: int = 1
    max_clock_steps: int = 1
    seen: dict[object, _Node] = field(default_factory=dict)
    queue: deque[object] = field(default_factory=deque)
    stepped: set[str] = field(default_factory=set)
    generated: int = 0
    tracker: Tracker = field(init=False)
    outside: set[object] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.tracker = Tracker(self.model)

    def replay(self, node: _Node, extra: tuple[Transition, ...] = ()) -> Run:
        return Run.replay(
            self.model,
            self.loop,
            self.max_tasks,
            node.initial,
            node.schedule + extra,
            max_faults=self.max_faults,
            max_clock_steps=self.max_clock_steps,
        )

    def fresh(self, node: _Node, key: object) -> Run:
        """Replay a node to expand it, and fail loud when the replay doesn't reach the state it recorded."""
        run = self.replay(node)
        if run.key() != key:
            run.close()
            raise ReplayDivergedError(
                "replaying the schedule " + format_schedule(node.initial, node.schedule) + " reached a different "
                "state than recording it did. Code under check keeps state tla-py doesn't restore (declare it with "
                "tla_py.state(...)) or depends on something outside the model (randomness, the real clock, I/O "
                "not declared with tla_py.realcode(...))"
            )
        return run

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
        failure = evaluate_properties(self.model, key, run.key, lambda: None, is_strict_throws=self.is_strict_throws)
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
) -> Result:
    """Start every async action with every argument list, and resume every task, from every reachable state."""
    environment = environment_of(model.module)
    if environment is not None:
        environment.capture()
    loop = asyncio.new_event_loop()
    try:
        return _search(
            _Search(model, loop, max_tasks, is_strict_throws, max_faults, max_clock_steps),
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
    search: _Search, node: _Node, transition: Transition
) -> Iterator[tuple[Transition, Run, Applied | Failed]]:
    """Take a transition once per combination of outcomes at the I/O calls it makes, each on a fresh replay.

    The first run picks the first outcome (the call succeeds) everywhere; each later one changes one
    choice of an earlier run and keeps the choices before it, so every combination is tried once.
    """
    pending: list[tuple[int, ...]] = [()]
    while pending:
        choices = pending.pop()
        attempt = dataclasses.replace(transition, choices=choices)
        run = search.replay(node)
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

    while search.queue:
        key = search.queue.popleft()
        node = search.seen[key]
        run = search.fresh(node, key)
        transitions = run.enabled()
        run.close()
        has_successor = False
        for base, label, action_name in transitions:
            for transition, run, outcome in _outcomes(search, node, base):
                try:
                    if isinstance(outcome, Failed):
                        message = describe_error(outcome.error, model)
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
        else:
            raise ValueError(f"can't read {token!r} as a step of a schedule")
    return initial, tuple(transitions)


def replay_labels(
    model: Model, max_tasks: int, initial: int, transitions: list[Transition], *, is_strict_throws: bool
) -> tuple[list[State], Run, asyncio.AbstractEventLoop]:
    """Run a schedule on the real Python, returning the module state after each transition.

    The caller closes the returned run and loop. A transition that doesn't step raises ModelBehaviorError.
    """
    loop = asyncio.new_event_loop()
    run = Run(model, loop, max_tasks)
    model.restore(model.initial_states[initial])
    states = [run.globals()]
    for transition in transitions:
        outcome = run.apply(transition, is_strict_throws=is_strict_throws)
        if outcome is not Applied.STEPPED:
            run.close()
            loop.close()
            raise ModelBehaviorError(f"{transition} gave {outcome} on the real Python")
        states.append(run.globals())
    return states, run, loop

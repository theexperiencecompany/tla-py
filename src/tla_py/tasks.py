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
import enum
import functools
import gc
import inspect
import sys
import types
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass, field

from tla_py.fingerprint import fingerprint
from tla_py.model import Action, Model, State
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


class UnschedulableAwaitError(Exception):
    """A task awaits something other than asyncio.sleep, an asyncio.Lock, or an async function of the model."""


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


@dataclass(frozen=True)
class Resume:
    slot: int


@dataclass(frozen=True)
class Call:
    action: Action
    arguments: tuple[object, ...]


Transition = Start | Resume | Call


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

    def __init__(self, model: Model, loop: asyncio.AbstractEventLoop, max_tasks: int) -> None:
        self.model = model
        self.loop = loop
        self.tasks: list[_Task | None] = [None] * max_tasks
        self.codes = frozenset(
            function.__code__
            for function in vars(model.module).values()
            if inspect.iscoroutinefunction(function) and getattr(function, "__module__", None) == model.module.__name__
        )

    @classmethod
    def replay(
        cls,
        model: Model,
        loop: asyncio.AbstractEventLoop,
        max_tasks: int,
        initial: int,
        schedule: tuple[Transition, ...],
    ) -> "Run":
        """Rebuild the configuration a schedule reaches; every step of it was a real step when it was recorded."""
        run = cls(model, loop, max_tasks)
        model.restore(model.initial_states[initial])
        for transition in schedule:
            # A recorded step never failed; a task that ended with its own error did step.
            outcome = run.apply(transition, is_strict_throws=False)
            if outcome is not Applied.STEPPED:
                run.close()
                raise ModelBehaviorError(f"replaying a recorded schedule gave {outcome} at {transition}; is it random?")
        return run

    # ------------------------------------------------------------- transitions

    def enabled(self) -> list[tuple[Transition, str, str]]:
        """Every transition worth trying here, with the label a trace shows for it and its action's name."""
        free = next((index for index, task in enumerate(self.tasks) if task is None), None)
        transitions: list[tuple[Transition, str, str]] = []
        for action in self.model.actions:
            for arguments in action.argument_lists:
                if not action.is_async:
                    transitions.append((Call(action, arguments), action.label(arguments), action.name))
                elif free is not None:
                    label = task_label(action.label(arguments), free + 1, is_resume=False)
                    transitions.append((Start(action, arguments), label, action.name))
        for index, task in enumerate(self.tasks):
            if task is not None and self._is_runnable(task):
                label = task_label(task.label(), index + 1, is_resume=True)
                transitions.append((Resume(index + 1), label, task.action.name))
        return transitions

    def apply(self, transition: Transition, *, is_strict_throws: bool) -> Applied | Failed:
        """Take one transition; REJECTED is a sync call that raised its own error, which is not a step."""
        match transition:
            case Call(action=action, arguments=arguments):
                try:
                    action.call(copy.deepcopy(arguments))
                except Exception as error:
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
                return self._advance(slot, task, is_strict_throws=is_strict_throws)
            case Resume(slot=slot):
                task = self.tasks[slot - 1]
                if task is None or not self._is_runnable(task):
                    return Applied.DISABLED
                awaited = task.awaited
                if isinstance(awaited, asyncio.Future) and not awaited.done():
                    # asyncio.sleep with a positive delay waits on a timer future; time is not modelled.
                    awaited.set_result(None)
                return self._advance(slot - 1, task, is_strict_throws=is_strict_throws)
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
            if is_strict_throws or not is_user_throw(error, self.model):
                return Failed(error)
            return Applied.STEPPED
        finally:
            asyncio.events._set_running_loop(None)
        self._leaf(task)
        return Applied.STEPPED

    def _frames(self, task: _Task) -> list[types.CoroutineType]:
        frames = []
        current: object = task.coroutine
        while isinstance(current, types.CoroutineType) and current.cr_code in self.codes:
            frames.append(current)
            current = current.cr_await
        return frames

    def _leaf(self, task: _Task) -> str:
        """Say what a suspended task waits for: a sleep or a lock; anything else can't be scheduled."""
        frames = self._frames(task)
        leaf = frames[-1].cr_await
        if isinstance(leaf, types.CoroutineType) and leaf.cr_code is SLEEP_CODE:
            return "sleep"
        if isinstance(leaf, types.CoroutineType) and leaf.cr_code is LOCK_ENTER_CODE:
            return "lock"
        frame = frames[-1].cr_frame
        raise UnschedulableAwaitError(
            f"{task.action.name} awaits {leaf!r} at {self.model.path.name}:{frame.f_lineno}; tla-py schedules "
            "only asyncio.sleep, async with on a module-level asyncio.Lock, and the module's own async functions"
        )

    def _is_runnable(self, task: _Task) -> bool:
        if self._leaf(task) == "lock":
            return isinstance(task.awaited, asyncio.Future) and task.awaited.done()
        return True

    def close(self) -> None:
        """Close the suspended coroutines before the objects they reference are dropped.

        Closing runs a task's finally blocks against the state of this discarded replay; the next replay
        restores state first. Cancellation is not part of what tla-py checks, so an error a task raises
        while it is closed is not a finding.
        """
        asyncio.events._set_running_loop(self.loop)
        try:
            for task in self.tasks:
                if task is not None:
                    with contextlib.suppress(Exception):
                        task.coroutine.close()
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
        """The module state as values, each lock as a LockState."""
        slots = self._waiter_slots()
        state: State = {}
        for name in self.model.state_names:
            value = getattr(self.model.module, name)
            state[name] = self._lock_state(value, slots) if isinstance(value, asyncio.Lock) else copy.deepcopy(value)
        return state

    def key(self) -> object:
        """Everything that decides what this configuration does next."""
        tasks = tuple(
            None if task is None else (task.action.name, fingerprint(task.arguments), self._task_key(task))
            for task in self.tasks
        )
        return (key_of(self.globals(), self.model), tasks)

    def _task_key(self, task: _Task) -> tuple[object, ...]:
        return tuple(
            (frame.cr_code.co_qualname, frame.cr_frame.f_lasti, *self._frame_contents(frame))
            for frame in self._frames(task)
        )

    def _frame_contents(self, frame: types.CoroutineType) -> tuple[object, object, object]:
        """Key a frame's locals, its evaluation stack, and the exception its except clause handles."""
        values, stack, handled = _frame_parts(frame)
        locals_key = tuple((name, _value_key(value, self.model)) for name, value in values.items())
        handled_key = None if handled is None else _value_key(handled, self.model)
        return locals_key, tuple(self._stack_key(item) for item in stack), handled_key

    def _stack_key(self, item: object) -> object:
        if isinstance(item, types.CoroutineType | types.GeneratorType | asyncio.Future):
            return ("awaiting",)
        if isinstance(item, types.MethodType) and isinstance(item.__self__, asyncio.Lock):
            return ("lock-exit",)
        if isinstance(item, ITERATOR_TYPES):
            return ("iterator", _value_key(tuple(_remaining(item)), self.model))
        return _value_key(item, self.model)

    def check_sharing(self) -> None:
        """Fail when a suspended task holds a mutable object that state or another task also holds."""
        owners: dict[int, str] = {}
        for name in self.model.state_names:
            for found in _mutables(getattr(self.model.module, name)):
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
                    for found in _mutables(value):
                        owner = owners.get(id(found))
                        if owner is not None and owner != f"task {index + 1}":
                            raise SharedStateError(
                                f"{code.co_qualname} holds {what} across the await at "
                                f"{self.model.path.name}:{frame.cr_frame.f_lineno}, and {owner} holds the same "
                                f"{type(found).__name__}. tla-py models values, so another task's change to it "
                                "would go unseen: copy it (list(...), dict(...)) before the await"
                            )
                        owners[id(found)] = f"task {index + 1}"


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


def key_of(state: State, model: Model) -> object:
    """Key module state, as Run.globals() or TLC's decoded trace gives it."""
    return tuple(_value_key(state[name], model) for name in model.state_names)


def _is_plain(item: object) -> bool:
    if isinstance(item, types.CoroutineType | types.GeneratorType | asyncio.Future):
        return False
    return not (isinstance(item, types.MethodType) and isinstance(item.__self__, asyncio.Lock))


def _remaining(iterator: object) -> list[object]:
    reduced = iterator.__reduce__()  # type: ignore[attr-defined]
    items = list(reduced[1][0])
    return items[reduced[2] :] if len(reduced) > 2 else items


def _mutables(value: object) -> Iterator[object]:
    """Yield every list, dict, set or object reachable from a value, through iterators too."""
    stack = [value]
    visited: set[int] = set()
    while stack:
        current = stack.pop()
        if id(current) in visited or isinstance(current, asyncio.Lock):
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


def _value_key(value: object, model: Model) -> object:
    if isinstance(value, BaseException):
        detail = str(value)
        return ("exception", type(value).__name__, detail, is_user_throw(value, model) if value.__traceback__ else True)
    if isinstance(value, asyncio.Lock) and not value._waiters:
        return ("lock", value._locked, (), False)
    if isinstance(value, LockState):
        return ("lock", value.locked, value.waiters, value.woken)
    return fingerprint(value)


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
    seen: dict[object, _Node] = field(default_factory=dict)
    queue: deque[object] = field(default_factory=deque)
    stepped: set[str] = field(default_factory=set)
    generated: int = 0

    def replay(self, node: _Node) -> Run:
        return Run.replay(self.model, self.loop, self.max_tasks, node.initial, node.schedule)

    def finish(self, outcome: Outcome, message: str = "", trace: list[Step] | None = None) -> Result:
        silent = tuple(action.name for action in self.model.actions if action.name not in self.stepped)
        depth = max((node.depth for node in self.seen.values()), default=0)
        return Result(outcome, message, trace or [], self.generated, len(self.seen), depth, len(self.queue), silent)

    def trace_to(self, key: object) -> list[Step]:
        steps = []
        current: object = key
        while current is not None:
            node = self.seen[current]
            steps.append(Step(node.label, node.state))
            current = node.parent
        return steps[::-1]

    def add(self, key: object, node: _Node, run: Run) -> Result | None:
        self.seen[key] = node
        failure = evaluate_properties(self.model, key, run.key, lambda: None, is_strict_throws=self.is_strict_throws)
        if failure:
            return self.finish(failure[0], failure[1], self.trace_to(key))
        self.queue.append(key)
        return None


def check_async(
    model: Model, *, is_strict_throws: bool, should_check_deadlock: bool, max_states: int, max_tasks: int
) -> Result:
    """Start every async action with every argument list, and resume every task, from every reachable state."""
    loop = asyncio.new_event_loop()
    try:
        return _search(
            _Search(model, loop, max_tasks, is_strict_throws),
            should_check_deadlock=should_check_deadlock,
            max_states=max_states,
        )
    finally:
        loop.close()


def _search(search: _Search, *, should_check_deadlock: bool, max_states: int) -> Result:
    model = search.model
    for index in range(len(model.initial_states)):
        node = _Node(None, INITIAL_LABEL, {}, 1, index, ())
        run = search.replay(node)
        try:
            search.generated += 1
            key = run.key()
            if key not in search.seen:
                node = _Node(None, INITIAL_LABEL, run.globals(), 1, index, ())
                if failed := search.add(key, node, run):
                    return failed
        finally:
            run.close()

    while search.queue:
        key = search.queue.popleft()
        node = search.seen[key]
        run = search.replay(node)
        transitions = run.enabled()
        has_successor = False
        for position, (transition, label, action_name) in enumerate(transitions):
            if position:
                run = search.replay(node)
            try:
                outcome = run.apply(transition, is_strict_throws=search.is_strict_throws)
                if isinstance(outcome, Failed):
                    message = describe_error(outcome.error, model)
                    return search.finish(Outcome.EXCEPTION, message, [*search.trace_to(key), Step(label, {})])
                if outcome is not Applied.STEPPED:
                    continue
                run.check_sharing()
                after_key = run.key()
                search.generated += 1
                if after_key == key:
                    continue
                has_successor = True
                search.stepped.add(action_name)
                if after_key in search.seen:
                    continue
                child = _Node(key, label, run.globals(), node.depth + 1, node.initial, (*node.schedule, transition))
                if failed := search.add(after_key, child, run):
                    return failed
                if len(search.seen) >= max_states:
                    return search.finish(
                        Outcome.BOUND, f"Stopped after {max_states:,} distinct states; the search is incomplete."
                    )
            finally:
                run.close()
        if not transitions:
            run.close()
        if should_check_deadlock and not has_successor:
            return search.finish(Outcome.DEADLOCK, "Deadlock reached.", search.trace_to(key))
    return search.finish(Outcome.PASSED)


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

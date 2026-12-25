"""The environment of real application code: I/O calls that interleave and fail, and the stand-ins behind them.

A model declares which calls are I/O with environment(...). Inside a checked step, each declared call
that returns an awaitable suspends its task first (another task may run before the reply), then, when
the task resumes, either runs the stand-in to completion in one step or raises an injected fault. A
declared call that returns a plain value cannot suspend, but can still fail. Outside a step (while an
invariant reads state, or while the module loads) a declared call is the plain call.

A stand-in's contents (a fakeredis server, an in-memory repository) are part of the checked state:
they are keyed with the module state, and restored to their initial contents before each replay.
"""

import asyncio
import copy
import functools
import inspect
import selectors
import sys
import types
from collections.abc import Awaitable, Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Protocol, TypeVar, runtime_checkable

from tla_py import determinism
from tla_py.copying import never_copied
from tla_py.determinism import clock
from tla_py.fingerprint import UnsupportedValueError, fingerprint

ENVIRONMENT_ATTRIBUTE = "__tla_environment__"
MAX_CALLS_ATTRIBUTE = "__tla_max_calls__"
EXPECTED_ATTRIBUTE = "__tla_expected__"
# On the function max_calls or expected returns for a bound method: the method.
METHOD_ATTRIBUTE = "__tla_method__"
# How long, on the stand-ins' virtual clock, one call may take; a stand-in still waiting then is stuck.
ENVIRONMENT_CALL_TIMEOUT_SECONDS = 10.0
SHOWN_RESULT_LENGTH = 40

Function = TypeVar("Function", bound=Callable[..., object])


class EnvironmentDeclarationError(BaseException):
    """An environment declaration tla-py can't honour, or a stand-in that misbehaves.

    A BaseException, so neither the code under check's except Exception nor a stand-in's answer swallows it.
    """


@dataclass(frozen=True)
class Fault:
    """A way an I/O call can fail: raise error before the call runs, or, with after=True, once it has run.

    after=True is an ambiguous outcome, such as a timeout on a write the server applied.
    """

    error: type[BaseException] | BaseException
    after: bool = False

    def make(self, description: str) -> BaseException:
        when = "after it ran" if self.after else "before it ran"
        if isinstance(self.error, BaseException):
            error = copy.copy(self.error)
        else:
            error = self.error(f"injected by tla-py: {description} failed {when}")
        error.__tla_injected__ = True  # type: ignore[attr-defined]
        return error

    def describe(self) -> str:
        name = self.error.__name__ if isinstance(self.error, type) else type(self.error).__name__
        return f"{name} (injected, {'after' if self.after else 'before'} the call ran)"


DEFAULT_FAULTS = (Fault(ConnectionError), Fault(TimeoutError, after=True))


def is_injected(error: BaseException) -> bool:
    """True for an error tla-py injected at an I/O call."""
    return getattr(error, "__tla_injected__", False) is True


# --------------------------------------------------------------------------- stand-ins


class StandIn(Protocol):
    """State behind environment calls that tla-py keys and restores.

    capture() runs once before a check; restore() puts back what it captured before every replay.
    key() must be equal exactly when two contents behave the same.
    """

    name: str

    def capture(self) -> None: ...
    def restore(self) -> None: ...
    def key(self) -> object: ...
    def show(self) -> object: ...
    def deadlines(self) -> Iterable[float]: ...
    def key_object(self, value: object) -> object | None: ...
    def owns(self, value: object) -> bool: ...


@runtime_checkable
class KeyedStandIn(StandIn, Protocol):
    """A stand-in whose contents are keys, and which can note the ones a block of code touches."""

    def tell_keys_apart(self, is_on: bool, *, ignores_order: bool) -> None: ...
    def watchers(self) -> frozenset[tuple[object, ...]]:
        """Each key a transaction watches, as Access names it, then what tells the transaction from others."""
        ...


@dataclass
class ObjectState:
    """A plain object's attributes, or a dict, list or set's contents, as state."""

    name: str
    target: object
    excluded: frozenset[str] = frozenset()
    initial: object = None

    def contents(self) -> object:
        if isinstance(self.target, dict | list | set):
            return self.target
        return {key: value for key, value in vars(self.target).items() if key not in self.excluded}

    def capture(self) -> None:
        try:
            self.initial = copy.deepcopy(self.contents())
            fingerprint(self.initial)
        except (UnsupportedValueError, TypeError) as error:
            raise EnvironmentDeclarationError(
                f"tla-py can't copy and compare the state of {self.name}: {error}. Pass state=False to "
                "environment(...) if its methods keep no state between calls, or declare its state separately"
            ) from error

    def restore(self) -> None:
        fresh = copy.deepcopy(self.initial)
        target = self.target
        if isinstance(target, dict) and isinstance(fresh, dict):
            target.clear()
            target.update(fresh)
        elif isinstance(target, list) and isinstance(fresh, list):
            target[:] = fresh
        elif isinstance(target, set) and isinstance(fresh, set):
            target.clear()
            target.update(fresh)
        elif isinstance(fresh, dict):
            for attribute in [key for key in vars(target) if key not in self.excluded and key not in fresh]:
                delattr(target, attribute)
            for attribute, value in fresh.items():
                setattr(target, attribute, value)

    def key(self) -> object:
        return fingerprint(self.contents())

    def show(self) -> object:
        return copy.deepcopy(self.contents())

    def deadlines(self) -> Iterable[float]:
        return ()

    def key_object(self, value: object) -> object | None:
        return ("stand-in", self.name) if value is self.target else None

    def owns(self, value: object) -> bool:
        return value is self.target


@dataclass
class OpaqueObject:
    """An object whose state never changes while the model runs, keyed by its name."""

    name: str
    target: object

    def capture(self) -> None:
        return None

    def restore(self) -> None:
        return None

    def key(self) -> object:
        return ()

    def show(self) -> object:
        return None

    def deadlines(self) -> Iterable[float]:
        return ()

    def key_object(self, value: object) -> object | None:
        return ("opaque", self.name) if value is self.target else None

    def owns(self, value: object) -> bool:
        return value is self.target


# --------------------------------------------------------------------------- what a block touched


class KeyHolder(Protocol):
    """Where a stand-in keeps some of its keys."""

    def expires(self, key: object) -> bool: ...


@dataclass
class Access:
    """What a block of code did to the stand-ins that tell their keys apart, such as a Redis server."""

    # Each key it touched, as the stand-in, the database and the key, and what holds it.
    keys: dict[tuple[object, ...], KeyHolder] = field(default_factory=dict)
    is_write: bool = False
    # Whether a key it touched expires, so what the block did depends on the time.
    reads_clock: bool = False
    # What it did that may touch any key; empty when it touched only these.
    whole: str = ""


_access: Access | None = None


def current_access() -> Access | None:
    """The record of the block running now, if someone asked for one."""
    return _access


@contextmanager
def noting_access() -> Iterator[Access]:
    """Record what the block does to the stand-ins that tell their keys apart."""
    global _access
    noted = Access()
    previous, _access = _access, noted
    try:
        yield noted
    finally:
        _access = previous
    noted.reads_clock = noted.reads_clock or any(holder.expires(key[-1]) for key, holder in noted.keys.items())


# --------------------------------------------------------------------------- calls


@dataclass(frozen=True)
class Point:
    """One declared I/O call."""

    name: str
    faults: tuple[Fault, ...]
    is_async: bool
    is_quiet: bool = False  # runs atomically, never fails and never suspends: cleanup such as releasing a connection
    on_loop: bool = False  # the stand-in waits on futures, so it runs on an event loop
    describe: Callable[[tuple[object, ...], dict[str, object]], str] | None = None
    # Notes what the call may touch beside the keys the stand-in sees it touch; None for code tla-py can't see into.
    note: Callable[[tuple[object, ...], Access], None] | None = None

    @property
    def runs_unseen_code(self) -> bool:
        """Whether answering it runs code that may read anything: the stand-in's own, or an exception class's."""
        errors = (fault.error if isinstance(fault.error, type) else type(fault.error) for fault in self.faults)
        return self.note is None or any(error.__module__ not in ("builtins", "redis.exceptions") for error in errors)

    def noted(self, arguments: tuple[object, ...]) -> None:
        if _access is not None and self.note is not None:
            self.note(arguments, _access)

    def description(self, arguments: tuple[object, ...], keywords: dict[str, object]) -> str:
        if self.describe is not None:
            return self.describe(arguments, keywords)
        shown = [_short(argument) for argument in arguments]
        shown += [f"{name}={_short(value)}" for name, value in keywords.items()]
        return f"{self.name}({', '.join(shown)})"


@dataclass
class Pending:
    """An I/O request in flight: the waiting task waits on its future, which only the engine resolves.

    It is answered (settled) and delivered as two steps: between the stand-in applying a write and the
    caller continuing, any other task may run, and requests of different tasks are answered in any order.
    """

    point: Point
    original: Callable[..., object]
    arguments: tuple[object, ...]
    keywords: dict[str, object]
    future: asyncio.Future | None = None
    is_settled: bool = False
    result: object = None
    error: BaseException | None = None

    def description(self) -> str:
        return self.point.description(self.arguments, self.keywords)

    def settle(self) -> None:
        """Run the call against the stand-in, or fail it; the waiting task sees the outcome when it resumes."""
        try:
            self.result = _perform(self.point, self.original, self.arguments, self.keywords)
        except Exception as error:
            self.error = error
        self.is_settled = True
        if self.future is not None and not self.future.done():
            self.future.set_result(None)

    def deliver(self) -> object:
        if self.error is not None:
            raise self.error
        return self.result


@dataclass
class StepContext:
    """The choices one step makes at its I/O calls, replayed from a recorded list and extended with 0s."""

    environment: "Environment"
    choices: tuple[int, ...]
    faults_left: int
    options: list[int] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    faulted: bool = False

    def choose(self, count: int) -> int:
        position = len(self.options)
        self.options.append(count)
        choice = self.choices[position] if position < len(self.choices) else 0
        if choice >= count:
            raise EnvironmentDeclarationError(
                f"replaying a step offered {count} outcomes at its I/O call {position + 1}, but the schedule "
                f"picked outcome {choice}; the code under check made different calls than when it was recorded"
            )
        return choice

    @property
    def taken(self) -> tuple[int, ...]:
        return tuple(self.choices[index] if index < len(self.choices) else 0 for index in range(len(self.options)))


_current: StepContext | None = None
_environment_loop: asyncio.AbstractEventLoop | None = None
# Set while a stand-in runs: a declared call it makes itself (a pipeline resetting itself) is part of its call.
_inside_stand_in = False


@contextmanager
def step(environment: "Environment", choices: tuple[int, ...], faults_left: int) -> Iterator[StepContext]:
    """Make the I/O calls inside one checked step choice points."""
    global _current
    context = StepContext(environment, choices, faults_left)
    previous, _current = _current, context
    try:
        yield context
    finally:
        _current = previous


class _SkippingSelector(selectors.DefaultSelector):  # type: ignore[misc,valid-type]
    """Never block: report what is ready now, and when nothing is, move the loop's time to its next timer."""

    def __init__(self) -> None:
        super().__init__()
        self.loop: _InstantLoop | None = None

    def select(self, timeout: float | None = None) -> list[tuple[selectors.SelectorKey, int]]:
        ready = super().select(0)
        if not ready and timeout is not None and timeout > 0 and self.loop is not None:
            self.loop.skipped += timeout
        return ready


class _InstantLoop(asyncio.SelectorEventLoop):
    """The stand-ins' event loop, on virtual time: a stand-in that polls with sleep() costs no real time.

    Stand-ins are in memory, so a wait among them is a poll or a timeout, never real I/O. fakeredis
    2.34 polls every 10ms for a reply, which under a loaded machine's timer slack took minutes per test.
    """

    def __init__(self) -> None:
        selector = _SkippingSelector()
        super().__init__(selector)
        selector.loop = self
        self.skipped = 0.0

    def time(self) -> float:
        return super().time() + self.skipped


never_copied(_InstantLoop)


def _loop() -> asyncio.AbstractEventLoop:
    global _environment_loop
    if _environment_loop is None or _environment_loop.is_closed():
        _environment_loop = _InstantLoop()
    return _environment_loop


def run_atomically(awaitable: Awaitable[object], *, on_loop: bool = True) -> object:
    """Run a stand-in's awaitable to completion now, so it is one step of the task.

    on_loop runs it on tla-py's own event loop, for a stand-in that waits on futures (fakeredis does);
    otherwise it is driven directly, which is much faster and suits an in-memory object.
    """
    global _inside_stand_in
    outer = asyncio.events._get_running_loop()
    task = None if outer is None else asyncio.current_task(outer)
    if task is not None:
        # Python 3.14 has one current task for a thread, not one for each loop, and runs no other until it is left.
        asyncio.tasks._leave_task(outer, task)  # type: ignore[attr-defined]
    asyncio.events._set_running_loop(None)
    _inside_stand_in = True
    try:
        with determinism.applied():
            if on_loop:
                return _loop().run_until_complete(_bounded(awaitable))
            return _drive(awaitable)
    finally:
        _inside_stand_in = False
        asyncio.events._set_running_loop(outer)
        if task is not None:
            asyncio.tasks._enter_task(outer, task)  # type: ignore[attr-defined]


def _drive(awaitable: Awaitable[object]) -> object:
    steps = awaitable.__await__()
    while True:
        try:
            waited = steps.send(None)
        except StopIteration as done:
            return done.value
        if waited is not None:
            steps.close()
            raise EnvironmentDeclarationError(
                f"a stand-in waited on {waited!r}; declare it with environment(..., on_loop=True) so tla-py "
                "runs it on an event loop"
            )


async def _bounded(awaitable: Awaitable[object]) -> object:
    try:
        return await asyncio.wait_for(awaitable, ENVIRONMENT_CALL_TIMEOUT_SECONDS)
    except TimeoutError as error:
        raise EnvironmentDeclarationError(
            f"a stand-in still hadn't answered one call after {ENVIRONMENT_CALL_TIMEOUT_SECONDS:.0f}s of its loop's "
            "virtual time; it waits on something that never comes (a blocking command, or a lock held by a "
            "discarded replay)"
        ) from error


def peek(awaitable: Awaitable[object]) -> object:
    """Await a stand-in's call from sync code, such as an invariant reading a fakeredis server."""
    return run_atomically(awaitable)


def _perform(point: Point, original: Callable[..., object], arguments: tuple, keywords: dict) -> object:
    context = _current
    if context is None:
        raise EnvironmentDeclarationError(f"{point.name} resumed outside a checked step")
    description = point.description(arguments, keywords)
    options: list[Fault | None] = [None]
    if context.faults_left > 0 and not point.is_quiet:
        options += point.faults
    fault = options[context.choose(len(options))] if len(options) > 1 else None
    if fault is not None:
        context.faults_left -= 1
        context.faulted = True
        context.notes.append(f"{description} raised {fault.describe()}")
    if fault is not None and not fault.after:
        raise fault.make(description)
    point.noted(arguments)
    result = original(*arguments, **keywords)
    if inspect.isawaitable(result):
        if not point.is_async:
            raise EnvironmentDeclarationError(
                f"{point.name} returned an awaitable, but tla-py read it as a plain call; declare it with "
                "environment(..., awaitable=[...]) so awaiting it is a place other tasks can run"
            )
        result = run_atomically(result, on_loop=point.on_loop)
    if fault is not None:
        raise fault.make(description)
    if point.is_async and not point.is_quiet:
        context.notes.append(f"{description} -> {_short(result)}")
    return result


async def _io(point: Point, original: Callable[..., object], arguments: tuple, keywords: dict) -> object:
    """An awaited I/O call: suspend until the engine settles it, then return its result or raise its error."""
    if point.is_quiet:
        return _perform(point, original, arguments, keywords)
    pending = Pending(point, original, arguments, keywords)
    pending.future = asyncio.get_running_loop().create_future()
    pending.future.__tla_pending__ = pending  # type: ignore[attr-defined]
    await pending.future
    return pending.deliver()


IO_CODE = _io.__code__


def _wrap(point: Point, original: Callable[..., object]) -> Callable[..., object]:
    if point.is_async:

        @functools.wraps(original)
        def call_async(*arguments: object, **keywords: object) -> object:
            if _current is None or _inside_stand_in:
                point.noted(arguments)
                return original(*arguments, **keywords)
            return _io(point, original, arguments, keywords)

        call_async.__tla_point__ = point  # type: ignore[attr-defined]
        return call_async

    @functools.wraps(original)
    def call(*arguments: object, **keywords: object) -> object:
        if _current is None or _inside_stand_in:
            return original(*arguments, **keywords)
        return _perform(point, original, arguments, keywords)

    call.__tla_point__ = point  # type: ignore[attr-defined]
    return call


# --------------------------------------------------------------------------- declarations


@dataclass
class Environment:
    """Everything one model declared: its stand-ins and the calls wrapped as I/O."""

    stand_ins: list[StandIn] = field(default_factory=list)
    points: list[Point] = field(default_factory=list)
    bindings: list[tuple[object, str, object]] = field(default_factory=list)

    def tell_keys_apart(self, is_on: bool, *, ignores_order: bool = False) -> None:
        """Have the stand-ins that can note which of their keys a block touches.

        ignores_order says nothing looks at all keys at once, so the order they were made in is no part of the state.
        """
        for stand_in in self.stand_ins:
            if isinstance(stand_in, KeyedStandIn):
                stand_in.tell_keys_apart(is_on, ignores_order=ignores_order)

    def watchers(self) -> frozenset[tuple[object, ...]]:
        """The keys transactions watch, each with who watches it."""
        return frozenset().union(*(item.watchers() for item in self.stand_ins if isinstance(item, KeyedStandIn)))

    def keyed(self) -> frozenset[int]:
        """Which of the stand-ins, by position, can tell their keys apart."""
        return frozenset(index for index, item in enumerate(self.stand_ins) if isinstance(item, KeyedStandIn))

    def capture(self) -> None:
        for stand_in in self.stand_ins:
            stand_in.capture()

    def restore(self) -> None:
        clock.reset()
        for target, attribute, value in self.bindings:
            setattr(target, attribute, value)
        for stand_in in self.stand_ins:
            stand_in.restore()

    def key(self) -> object:
        return tuple(stand_in.key() for stand_in in self.stand_ins)

    def show(self) -> dict[str, object]:
        return {
            stand_in.name: stand_in.show()
            for stand_in in self.stand_ins
            if stand_in.name and not isinstance(stand_in, OpaqueObject)
        }

    def next_deadline(self) -> float | None:
        later = [moment for stand_in in self.stand_ins for moment in stand_in.deadlines() if moment > clock.moment]
        return min(later, default=None)

    def key_object(self, value: object) -> object | None:
        for stand_in in self.stand_ins:
            found = stand_in.key_object(value)
            if found is not None:
                return found
        return None

    def owns(self, value: object) -> bool:
        return any(stand_in.owns(value) for stand_in in self.stand_ins)


def _declaring_environment(depth: int) -> Environment:
    if _current is not None:
        # Inside a checked step the declaration would run again on every replay, adding a stand-in each time.
        name = sys._getframe(depth - 1).f_code.co_name
        raise EnvironmentDeclarationError(f"tla_py.{name}(...) belongs at module level, not inside an action")
    caller = sys._getframe(depth).f_globals
    found = caller.get(ENVIRONMENT_ATTRIBUTE)
    if found is None:
        found = caller[ENVIRONMENT_ATTRIBUTE] = Environment()
    return found


def environment_of(module: types.ModuleType) -> Environment | None:
    """The environment a model module declared, if any."""
    return getattr(module, ENVIRONMENT_ATTRIBUTE, None)


def environment(
    *targets: object,
    faults: Iterable[Fault | type[BaseException]] | None = None,
    methods: Iterable[str] | None = None,
    awaitable: Iterable[str] = (),
    state: bool = True,
    name: str | None = None,
    on_loop: bool = False,
) -> None:
    """Declare calls that are I/O: each one is a place other tasks can run and a place the call can fail.

    A target is an object (its public methods; its attributes are state unless state=False), a class (its
    public methods, for every instance), a bound method, a module-level function (replaced wherever a module
    holds it), or a redis.asyncio client such as fakeredis.FakeAsyncRedis (every command; the server's
    contents are state, with expiry on tla-py's logical clock). A method is awaited I/O when it is an async
    def, or when it is named in awaitable; any other method is a plain call that can fail but not suspend.
    faults are exception classes or instances (raised before the call runs) or Fault(...) values; each
    target kind has its own default. on_loop runs a stand-in that waits on futures on an event loop.
    The functions are replaced in place, so code that already imported
    the object or function sees the I/O points.
    """
    declared = _declaring_environment(2)
    chosen = None if faults is None else tuple(_as_fault(fault) for fault in faults)
    for target in targets:
        if _is_redis_client(target):
            from tla_py import fakeredis_support

            server_state = fakeredis_support.declare(target, chosen, name or "redis", declared)
            if server_state is not None:
                declared.stand_ins.append(server_state)
        elif isinstance(target, types.MethodType):
            _wrap_method(declared, target.__self__, target.__name__, chosen or DEFAULT_FAULTS, awaitable, on_loop)
        elif isinstance(target, types.FunctionType | types.BuiltinFunctionType):
            _wrap_function(declared, target, chosen or DEFAULT_FAULTS, awaitable, on_loop)
        elif isinstance(target, type):
            for method in _public_methods(target, methods):
                _wrap_class_method(declared, target, method, chosen or DEFAULT_FAULTS, awaitable, on_loop)
        else:
            wrapped = [
                _wrap_method(declared, target, method, chosen or DEFAULT_FAULTS, awaitable, on_loop)
                for method in _public_methods(type(target), methods)
            ]
            label = name or type(target).__name__
            declared.stand_ins.append(
                ObjectState(label, target, frozenset(wrapped)) if state else OpaqueObject(label, target)
            )


def bind(target: object, **values: object) -> None:
    """Point code under check at stand-ins: set attributes on a module or object now and before every replay.

    Two models of one application module in one process each get their own stand-ins this way.
    """
    declared = _declaring_environment(2)
    for attribute, value in values.items():
        setattr(target, attribute, value)
        declared.bindings.append((target, attribute, value))


def state(*targets: object, name: str | None = None) -> None:
    """Declare in-memory state that lives outside the model module, such as an application singleton's cache.

    Its contents are keyed with the model's state and restored before every replay.
    """
    declared = _declaring_environment(2)
    for target in targets:
        declared.stand_ins.append(ObjectState(name or type(target).__name__, target))


def opaque(target: object, name: str | None = None) -> object:
    """Declare an object whose state never changes while the model runs; a task may hold it across an await."""
    _declaring_environment(2).stand_ins.append(OpaqueObject(name or type(target).__name__, target))
    return target


def max_calls(count: int) -> Callable[[Function], Function]:
    """Let the checker run an action at most count times in a behaviour, without a hand-written counter."""
    if count < 1:
        raise ValueError("max_calls needs a positive count")

    def mark(function: Function) -> Function:
        function = _markable(function)  # type: ignore[assignment]
        setattr(function, MAX_CALLS_ATTRIBUTE, count)
        return function

    return mark


def _markable(function: Callable[..., object]) -> Callable[..., object]:
    """The function itself, or for a bound method, which holds no attributes, a function that calls it."""
    if not isinstance(function, types.MethodType):
        return function

    @functools.wraps(function)
    def call(*arguments: object, **keywords: object) -> object:
        return function(*arguments, **keywords)

    setattr(call, METHOD_ATTRIBUTE, function)
    return call


def expected(*errors: type[BaseException]) -> Callable[[Function], Function]:
    """Name the exceptions an action may end with by design; with --crashes, any other one is a finding."""
    if not errors or not all(isinstance(error, type) and issubclass(error, BaseException) for error in errors):
        raise ValueError("expected takes exception classes, such as expected(ValueError, KeyError)")

    def mark(function: Function) -> Function:
        function = _markable(function)  # type: ignore[assignment]
        setattr(function, EXPECTED_ATTRIBUTE, (*getattr(function, EXPECTED_ATTRIBUTE, ()), *errors))
        return function

    return mark


def _as_fault(fault: Fault | type[BaseException] | BaseException) -> Fault:
    return fault if isinstance(fault, Fault) else Fault(fault)


def _is_redis_client(target: object) -> bool:
    module = sys.modules.get("redis.asyncio")
    return module is not None and isinstance(target, module.Redis)


def _public_methods(cls: type, methods: Iterable[str] | None) -> list[str]:
    if methods is not None:
        return list(methods)
    return [
        name
        for name, value in inspect.getmembers(cls)
        if not name.startswith("_") and (inspect.isfunction(value) or inspect.ismethoddescriptor(value))
    ]


def _point(name: str, function: object, faults: tuple[Fault, ...], awaitable: Iterable[str], on_loop: bool) -> Point:
    unwrapped = inspect.unwrap(function) if callable(function) else function  # type: ignore[arg-type]
    is_async = inspect.iscoroutinefunction(unwrapped) or name.rsplit(".", 1)[-1] in set(awaitable)
    return Point(name, faults, is_async, on_loop=on_loop)


def _wrap_method(
    declared: Environment,
    target: object,
    method: str,
    faults: tuple[Fault, ...],
    awaitable: Iterable[str],
    on_loop: bool,
) -> str:
    bound = getattr(target, method)
    if hasattr(bound, "__tla_point__"):
        return method
    point = _point(f"{type(target).__name__}.{method}", bound, faults, awaitable, on_loop)
    try:
        setattr(target, method, _wrap(point, bound))
    except AttributeError as error:
        raise EnvironmentDeclarationError(
            f"tla-py can't replace {point.name} on the object (it has no __dict__); declare its class instead"
        ) from error
    declared.points.append(point)
    return method


def _wrap_class_method(
    declared: Environment, cls: type, method: str, faults: tuple[Fault, ...], awaitable: Iterable[str], on_loop: bool
) -> None:
    function = inspect.getattr_static(cls, method)
    if hasattr(function, "__tla_point__"):
        return
    point = _point(f"{cls.__name__}.{method}", function, faults, awaitable, on_loop)
    wrapped = _wrap(point, function)
    setattr(cls, method, wrapped)
    declared.points.append(point)


def _wrap_function(
    declared: Environment,
    function: Callable[..., object],
    faults: tuple[Fault, ...],
    awaitable: Iterable[str],
    on_loop: bool,
) -> None:
    point = _point(function.__name__, function, faults, awaitable, on_loop)
    wrapped = _wrap(point, function)
    replaced = 0
    for module in list(sys.modules.values()):
        namespace = getattr(module, "__dict__", None)
        if not isinstance(namespace, dict):
            continue
        for attribute, value in list(namespace.items()):
            if value is function:
                namespace[attribute] = wrapped
                replaced += 1
    caller = sys._getframe(3).f_globals
    for attribute, value in list(caller.items()):
        if value is function:
            caller[attribute] = wrapped
            replaced += 1
    if not replaced:
        raise EnvironmentDeclarationError(f"tla-py found no module that holds {function.__name__} to replace it in")
    declared.points.append(point)


def _short(value: object) -> str:
    shown = repr(value)
    return shown if len(shown) <= SHOWN_RESULT_LENGTH else shown[: SHOWN_RESULT_LENGTH - 3] + "..."

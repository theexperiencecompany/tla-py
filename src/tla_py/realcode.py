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
import math
import selectors
import sys
import time
import types
from collections.abc import Awaitable, Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Protocol, TypeVar

from tla_py.fingerprint import UnsupportedValueError, fingerprint

ENVIRONMENT_ATTRIBUTE = "__tla_environment__"
MAX_CALLS_ATTRIBUTE = "__tla_max_calls__"
# How long, on the stand-ins' virtual clock, one call may take; a stand-in still waiting then is stuck.
ENVIRONMENT_CALL_TIMEOUT_SECONDS = 10.0
# The logical clock starts at a fixed, realistic Unix time so code doing date arithmetic on it behaves.
CLOCK_EPOCH = 1_767_225_600.0  # 2026-01-01T00:00:00Z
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


@dataclass
class ObjectState:
    """A plain object's attributes, or a dict, list or set's contents, as state."""

    name: str
    target: object
    excluded: frozenset[str] = frozenset()
    initial: object = None

    def _contents(self) -> object:
        if isinstance(self.target, dict | list | set):
            return self.target
        return {key: value for key, value in vars(self.target).items() if key not in self.excluded}

    def capture(self) -> None:
        try:
            self.initial = copy.deepcopy(self._contents())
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
        return fingerprint(self._contents())

    def show(self) -> object:
        return copy.deepcopy(self._contents())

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

    def description(self, arguments: tuple[object, ...], keywords: dict[str, object]) -> str:
        if self.describe is not None:
            return self.describe(arguments, keywords)
        shown = [_short(argument) for argument in arguments]
        shown += [f"{name}={_short(value)}" for name, value in keywords.items()]
        return f"{self.name}({', '.join(shown)})"


@dataclass
class Pending:
    """An I/O request in flight; the engine sees it as the value the waiting task yielded.

    It is answered (settled) and delivered as two steps: between the stand-in applying a write and the
    caller continuing, any other task may run, and requests of different tasks are answered in any order.
    """

    point: Point
    original: Callable[..., object]
    arguments: tuple[object, ...]
    keywords: dict[str, object]
    is_settled: bool = False
    result: object = None
    error: BaseException | None = None

    def __await__(self) -> Iterator["Pending"]:
        yield self

    def description(self) -> str:
        return self.point.description(self.arguments, self.keywords)

    def settle(self) -> None:
        """Run the call against the stand-in, or fail it; the waiting task sees the outcome when it resumes."""
        try:
            self.result = _perform(self.point, self.original, self.arguments, self.keywords)
        except Exception as error:
            self.error = error
        self.is_settled = True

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
    asyncio.events._set_running_loop(None)
    _inside_stand_in = True
    try:
        with clock.applied():
            if on_loop:
                return _loop().run_until_complete(_bounded(awaitable))
            return _drive(awaitable)
    finally:
        _inside_stand_in = False
        asyncio.events._set_running_loop(outer)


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
    await pending
    return pending.deliver()


IO_CODE = _io.__code__


def _wrap(point: Point, original: Callable[..., object]) -> Callable[..., object]:
    if point.is_async:

        @functools.wraps(original)
        def call_async(*arguments: object, **keywords: object) -> object:
            if _current is None or _inside_stand_in:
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
        return {stand_in.name: stand_in.show() for stand_in in self.stand_ins if not isinstance(stand_in, OpaqueObject)}

    def next_deadline(self) -> float | None:
        later = [moment for stand_in in self.stand_ins for moment in stand_in.deadlines() if moment > clock.now()]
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
        setattr(function, MAX_CALLS_ATTRIBUTE, count)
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


# --------------------------------------------------------------------------- time


class Clock:
    """Logical time: it stands still while code runs and moves only when the checker advances it.

    The checker advances it, as an action, to the next moment a stand-in's state changes by itself (a key
    expiring), so every order of "the TTL ran out" against the tasks' steps is explored. While a step
    runs, time.time() reads this clock too, so code that stamps or compares times is deterministic.
    """

    def __init__(self) -> None:
        self._now = CLOCK_EPOCH
        self._real_time = time.time
        self._binding_modules = -1
        self._cached_bindings: list[tuple[dict[str, object], str, object]] = []

    def now(self) -> float:
        return self._now

    def time(self) -> float:
        return self._now

    def reset(self) -> None:
        self._now = CLOCK_EPOCH

    def advance_to(self, moment: float) -> None:
        if moment < self._now:
            raise EnvironmentDeclarationError("time can't go backwards")
        self._now = moment

    def elapsed(self) -> float:
        return self._now - CLOCK_EPOCH

    @contextmanager
    def applied(self) -> Iterator[None]:
        """Make time.time(), time.monotonic(), time.perf_counter() and their _ns forms read the logical clock,
        under every name a module bound them to (from time import time binds its own)."""
        if time.time is not self._real_time:
            yield
            return
        replacements = self._replacements()
        bindings = self._bindings(replacements)
        for namespace, attribute, real in bindings:
            namespace[attribute] = replacements[id(real)]
        try:
            yield
        finally:
            for namespace, attribute, real in bindings:
                namespace[attribute] = real

    def _replacements(self) -> dict[int, Callable[[], float | int]]:
        """The logical stand-in for each real clock function, by its id."""
        logical = {
            _REAL_CLOCKS[0]: self.time,
            _REAL_CLOCKS[1]: self._time_ns,
            _REAL_CLOCKS[2]: self.elapsed,
            _REAL_CLOCKS[3]: self._elapsed_ns,
            _REAL_CLOCKS[4]: self.elapsed,
            _REAL_CLOCKS[5]: self._elapsed_ns,
        }
        return {id(real): fake for real, fake in logical.items()}

    def _bindings(self, replacements: dict[int, object]) -> list[tuple[dict[str, object], str, object]]:
        """Every module attribute that holds a real clock function, found again only when modules were added."""
        if self._binding_modules != len(sys.modules):
            found = []
            for module in list(sys.modules.values()):
                namespace = getattr(module, "__dict__", None)
                if isinstance(namespace, dict):
                    found += [
                        (namespace, name, value) for name, value in list(namespace.items()) if id(value) in replacements
                    ]
            self._cached_bindings = found
            self._binding_modules = len(sys.modules)
        return self._cached_bindings

    def _elapsed_ns(self) -> int:
        return math.floor(self.elapsed() * 1_000_000_000)

    def _time_ns(self) -> int:
        return math.floor(self._now * 1_000_000_000)


_REAL_TIME_NS = time.time_ns
# The real clock functions, read once: every one a module may have bound under its own name.
_REAL_CLOCKS = (time.time, time.time_ns, time.monotonic, time.monotonic_ns, time.perf_counter, time.perf_counter_ns)
clock = Clock()

"""What code under check sees of the outside world inside a checked step.

A replay must rebuild exactly the state its recording reached, so inside a step:

- time.time, time_ns, monotonic, perf_counter (and their _ns forms), datetime.now, utcnow and today
  read tla-py's logical clock, which moves only when the checker moves it;
- random's module functions, a fresh random.Random(), os.urandom (so secrets and uuid4 too), uuid1,
  and any module's uuid6 or uuid7 function draw from a stream seeded by the task that calls them, so
  one task's numbers don't depend on when another task ran, and every replay draws the same ones;
- asyncio.as_completed starts the coroutines it is given in the order they are given;
- starting a thread stops the check, naming the call site: tla-py doesn't interleave threads.

Each is replaced under every name a module bound it to (from time import time binds its own), and put
back when the step ends.
"""

import asyncio
import concurrent.futures
import contextlib
import datetime
import functools
import hashlib
import inspect
import math
import os
import random
import sys
import sysconfig
import threading
import time
import traceback
import types
import uuid
from collections.abc import Awaitable, Callable, Coroutine, Iterable, Iterator
from dataclasses import dataclass, field

UUID_EPOCH_OFFSET = 0x01B21DD213814000  # 100ns intervals from 1582-10-15 to 1970-01-01
TIME_ORDERED_UUIDS = ("uuid6", "uuid7")
OUTSIDE_STREAM = "<outside a task>"
STDLIB = sysconfig.get_paths()["stdlib"]
LIBRARY_DIRECTORIES = tuple({STDLIB, sysconfig.get_paths()["purelib"]})
ASYNCIO_DIRECTORY = os.path.dirname(asyncio.__file__)
OWN_DIRECTORY = os.path.dirname(__file__)
THREADING_DIRECTORIES = (os.path.dirname(threading.__file__), os.path.dirname(concurrent.futures.__file__))

_REAL_DATETIME = datetime.datetime
_REAL_DATE = datetime.date
_REAL_SEED = random.Random.seed
_REAL_THREAD_START = threading.Thread.start
_REAL_SUBMIT = concurrent.futures.ThreadPoolExecutor.submit
_REAL_AS_COMPLETED = asyncio.as_completed
_REAL_ALL_TASKS = asyncio.all_tasks
_REAL_JOIN = asyncio.Queue.join
_REAL_TASK_DONE = asyncio.Queue.task_done


# The logical clock starts at a fixed, realistic Unix time so code doing date arithmetic on it behaves.
CLOCK_EPOCH = 1_767_225_600.0  # 2026-01-01T00:00:00Z


class Clock:
    """Logical time: it stands still while code runs and moves only when the checker advances it.

    The checker advances it, as an action, to the next moment a stand-in's state changes by itself (a key
    expiring) or a timer is due, so every order of "the time ran out" against the tasks' steps is explored.
    """

    def __init__(self) -> None:
        self._now = CLOCK_EPOCH
        # Whether the code under check asked for the time since this was last cleared.
        self.is_read = False

    @property
    def moment(self) -> float:
        """The logical time, for tla-py itself."""
        return self._now

    def now(self) -> float:
        """The logical time, for the code under check, which is noted to depend on it."""
        self.is_read = True
        return self._now

    def time(self) -> float:
        """The logical time, as time.time() reads it inside a step."""
        return self.now()

    def reset(self) -> None:
        self._now = CLOCK_EPOCH

    def advance_to(self, moment: float) -> None:
        if moment < self._now:
            raise ValueError("time can't go backwards")
        self._now = moment

    def elapsed(self) -> float:
        return self.now() - CLOCK_EPOCH


clock = Clock()


class ThreadStartError(BaseException):
    """Code under check started a thread inside a step; tla-py doesn't interleave threads.

    A BaseException, so the code's own except Exception doesn't swallow it.
    """


# --------------------------------------------------------------------------- streams


@dataclass
class _Stream:
    numbers: random.Random
    module_state: object
    draws: int = 0
    # Whether the code drew from it: only then where it stands decides what the code does next.
    is_used: bool = False


@dataclass
class Streams:
    """The random numbers of one replay: one stream per task, named the same on every replay."""

    streams: dict[str, _Stream] = field(default_factory=dict)
    current: _Stream | None = None
    # Time-ordered ids (uuid1, uuid6, uuid7) count up across the whole replay, so they keep their order.
    ticks: int = 0
    refused: BaseException | None = None

    def reset(self) -> None:
        self.streams.clear()
        self.current = None
        self.ticks = 0
        self.refused = None

    @contextlib.contextmanager
    def of(self, name: str) -> Iterator[None]:
        """Draw from the stream of the task or call named name while the block runs."""
        stream = self.streams.get(name)
        if stream is None:
            seed = int.from_bytes(hashlib.sha256(name.encode()).digest()[:8], "big")
            stream = self.streams[name] = _Stream(random.Random(seed), random.Random(seed ^ 1).getstate())
        previous, self.current = self.current, stream
        outer = random._inst.getstate()  # type: ignore[attr-defined]
        random._inst.setstate(stream.module_state)  # type: ignore[attr-defined]
        try:
            yield
        finally:
            after = random._inst.getstate()  # type: ignore[attr-defined]
            if after != stream.module_state:
                stream.module_state = after
                stream.is_used = True
            random._inst.setstate(outer)  # type: ignore[attr-defined]
            self.current = previous

    def positions(self) -> tuple[tuple[str, int, int], ...]:
        """Where each stream the code drew from stands, which the state key must hold."""
        return tuple(
            sorted(
                (name, stream.draws, hash(stream.module_state))
                for name, stream in self.streams.items()
                if stream.is_used
            )
        )

    def drawn(self) -> dict[str, object]:
        """What changes when code draws a number: where its stream stands, and the count time-ordered ids share."""
        return {name: where for name, *where in self.positions()} | {"": self.ticks}

    def bits(self, count: int) -> int:
        stream = self._drawn()
        return stream.numbers.getrandbits(count)

    def bytes(self, count: int) -> bytes:
        stream = self._drawn()
        return stream.numbers.randbytes(count)

    def _drawn(self) -> _Stream:
        stream = self._stream()
        stream.draws += 1
        stream.is_used = True
        return stream

    def tick(self) -> int:
        """The next moment for a time-ordered id, in 100ns since 1582: the logical clock, then one more each call."""
        self._drawn()
        self.ticks += 1
        return math.floor(clock.now() * 10_000_000) + UUID_EPOCH_OFFSET + self.ticks

    def _stream(self) -> _Stream:
        if self.current is None:
            # Outside a task (an invariant reading a stand-in): one fixed stream per replay.
            with self.of(OUTSIDE_STREAM):
                return self.streams[OUTSIDE_STREAM]
        return self.current


streams = Streams()


# --------------------------------------------------------------------------- replacements


def _elapsed() -> float:
    return clock.elapsed()


def _now_ns() -> int:
    return math.floor(clock.now() * 1_000_000_000)


def _elapsed_ns() -> int:
    return math.floor(_elapsed() * 1_000_000_000)


def _urandom(count: int) -> bytes:
    return streams.bytes(count)


def _uuid1(node: int | None = None, clock_seq: int | None = None) -> uuid.UUID:
    moment = streams.tick()
    sequence = streams.bits(14) if clock_seq is None else clock_seq
    node = streams.bits(48) | (1 << 40) if node is None else node
    fields = (
        moment & 0xFFFFFFFF,
        (moment >> 32) & 0xFFFF,
        (moment >> 48) & 0x0FFF | (1 << 12),
        (sequence >> 8) & 0x3F | 0x80,
        sequence & 0xFF,
        node,
    )
    return uuid.UUID(fields=fields)


def _time_ordered(function: types.FunctionType) -> Callable[..., uuid.UUID]:
    """A uuid6 or uuid7 that counts up on the logical clock; it returns the module's own UUID class if it has one."""
    made = function.__globals__.get("UUID", uuid.UUID)
    version = 6 if function.__name__ == "uuid6" else 7

    def time_ordered(*arguments: object, **keywords: object) -> uuid.UUID:
        moment = streams.tick()
        if version == 6:
            sequence = keywords.get("clock_seq", arguments[1] if len(arguments) > 1 else None)
            node = keywords.get("node", arguments[0] if arguments else None)
            value = ((moment >> 12) & 0xFFFFFFFFFFFF) << 80 | (0x6000 | moment & 0x0FFF) << 64
            value |= (0x8000 | (streams.bits(14) if sequence is None else sequence) & 0x3FFF) << 48  # type: ignore[operator]
            value |= (streams.bits(48) if node is None else node) & 0xFFFFFFFFFFFF  # type: ignore[operator]
        else:
            milliseconds = (moment - UUID_EPOCH_OFFSET) // 10_000
            value = (milliseconds & 0xFFFFFFFFFFFF) << 80 | (0x7000 | moment % 10_000 & 0x0FFF) << 64
            value |= (0x8000 << 48) | streams.bits(62)
        return made(int=value)

    time_ordered.__name__ = function.__name__
    time_ordered.__wrapped__ = function  # type: ignore[attr-defined]
    return time_ordered


def _seed(self: random.Random, a: object = None, version: int = 2) -> None:
    """A Random seeded with nothing draws its seed from the task's stream instead of the OS."""
    if a is None and streams.current is not None:
        a = streams.bits(64)
    _REAL_SEED(self, a, version)


class _ClockClass(type):
    """isinstance against the clock's datetime is isinstance against the real one."""

    real: type

    def __instancecheck__(cls, instance: object) -> bool:
        return isinstance(instance, cls.real)

    def __subclasscheck__(cls, subclass: type) -> bool:
        return issubclass(subclass, cls.real)


class ClockDatetime(_REAL_DATETIME, metaclass=_ClockClass):  # type: ignore[misc]
    """datetime.datetime whose now, utcnow and today read the logical clock; it makes plain datetimes."""

    real = _REAL_DATETIME

    def __new__(cls, *arguments: object, **keywords: object) -> datetime.datetime:  # type: ignore[misc]
        return _REAL_DATETIME(*arguments, **keywords)  # type: ignore[arg-type]

    @classmethod
    def now(cls, tz: datetime.tzinfo | None = None) -> datetime.datetime:  # type: ignore[override]
        return _REAL_DATETIME.fromtimestamp(clock.now(), tz)

    @classmethod
    def utcnow(cls) -> datetime.datetime:  # type: ignore[override]
        return _REAL_DATETIME.fromtimestamp(clock.now(), datetime.UTC).replace(tzinfo=None)

    @classmethod
    def today(cls) -> datetime.datetime:  # type: ignore[override]
        return _REAL_DATETIME.fromtimestamp(clock.now())


class ClockDate(_REAL_DATE, metaclass=_ClockClass):  # type: ignore[misc]
    """datetime.date whose today reads the logical clock; it makes plain dates."""

    real = _REAL_DATE

    def __new__(cls, *arguments: object, **keywords: object) -> datetime.date:  # type: ignore[misc]
        return _REAL_DATE(*arguments, **keywords)  # type: ignore[arg-type]

    @classmethod
    def today(cls) -> datetime.date:  # type: ignore[override]
        return _REAL_DATE.fromtimestamp(clock.now())


def _as_completed(waited: object, **keywords: object) -> object:
    """asyncio's own starts coroutines in the order of a set, which goes by address: start them here, as given."""
    if asyncio.isfuture(waited) or asyncio.iscoroutine(waited):
        return _REAL_AS_COMPLETED(waited, **keywords)  # type: ignore[arg-type]
    if inspect.isgeneratorfunction(_REAL_AS_COMPLETED):
        # Before Python 3.13 nothing starts until the first one is asked for.
        return (item for given in (waited,) for item in _REAL_AS_COMPLETED(_started(given), **keywords))  # type: ignore[arg-type]
    return _REAL_AS_COMPLETED(_started(waited), **keywords)  # type: ignore[arg-type]


def _started(waited: Iterable[Awaitable[object]]) -> list[asyncio.Future]:
    return [asyncio.ensure_future(item) for item in dict.fromkeys(waited)]


class TasksLookedAt:
    """Whether code asked for all of the loop's tasks, and so depends on any that starts or ends."""

    is_read = False


def _all_tasks(loop: asyncio.AbstractEventLoop | None = None) -> set[asyncio.Task]:
    TasksLookedAt.is_read = True
    return _REAL_ALL_TASKS(loop)


class OpenWorkLookedAt:
    """Whether code asked a queue for its work to be done, or said some of it is, and so depends on how much is left."""

    is_read = False


def _join(self: asyncio.Queue) -> Coroutine[object, object, None]:
    OpenWorkLookedAt.is_read = True
    return _REAL_JOIN(self)


def _task_done(self: asyncio.Queue) -> None:
    OpenWorkLookedAt.is_read = True
    _REAL_TASK_DONE(self)


def _refuse_thread(what: str) -> None:
    error = ThreadStartError(
        f"{_call_site()} starts a thread ({what}); tla-py doesn't interleave threads yet, so it can't check this "
        "step. Check the framework's async path instead (an async def in place of a sync callback)"
    )
    streams.refused = error
    raise error


def _thread_start(self: threading.Thread) -> None:
    _refuse_thread(f"threading.Thread {self.name}")


def _submit(
    self: concurrent.futures.ThreadPoolExecutor, function: Callable[..., object], /, *a: object, **k: object
) -> None:
    while isinstance(function, functools.partial):
        function = function.func
    _refuse_thread(f"ThreadPoolExecutor.submit of {getattr(function, '__qualname__', type(function).__qualname__)}")


def _call_site() -> str:
    """Where the thread starts (the innermost frame past threading and asyncio) and the user code that got there."""
    skipped = (*THREADING_DIRECTORIES, ASYNCIO_DIRECTORY, OWN_DIRECTORY)
    stack = [frame for frame in traceback.extract_stack() if not frame.filename.startswith(skipped)]
    if not stack:
        return "code under check"
    innermost = stack[-1]
    site = f"{os.path.basename(innermost.filename)}:{innermost.lineno}"
    user = [frame for frame in stack if not frame.filename.startswith(LIBRARY_DIRECTORIES)]
    if user and user[-1] is not innermost:
        site += f", called from {os.path.basename(user[-1].filename)}:{user[-1].lineno}"
    return site


# --------------------------------------------------------------------------- applying

_FAKES: dict[int, object] = {
    id(time.time): clock.now,
    id(time.time_ns): _now_ns,
    id(time.monotonic): _elapsed,
    id(time.monotonic_ns): _elapsed_ns,
    id(time.perf_counter): _elapsed,
    id(time.perf_counter_ns): _elapsed_ns,
    id(os.urandom): _urandom,
    id(uuid.uuid1): _uuid1,
    id(asyncio.as_completed): _as_completed,
    id(asyncio.all_tasks): _all_tasks,
}
# Replaced only outside the standard library (and in datetime itself), whose modules compare types exactly.
_DATETIME_FAKES: dict[int, object] = {id(_REAL_DATETIME): ClockDatetime, id(_REAL_DATE): ClockDate}

Binding = tuple[dict[str, object], str, object, object]


@dataclass
class _Bindings:
    """Every module attribute holding something replaced inside a step, found again only when modules were added."""

    loaded: tuple[int, object] | None = None
    found: list[Binding] = field(default_factory=list)
    time_ordered: dict[int, object] = field(default_factory=dict)

    def current(self) -> list[Binding]:
        # The count alone misses a module that took a forgotten one's place; the newest is always last.
        loaded = (len(sys.modules), next(reversed(sys.modules.values())))
        if self.loaded is None or loaded[0] != self.loaded[0] or loaded[1] is not self.loaded[1]:
            self.loaded = loaded
            self.found = self._scan()
        return self.found

    def _scan(self) -> list[Binding]:
        modules = [
            module
            for module in list(sys.modules.values())
            if isinstance(getattr(module, "__dict__", None), dict) and not _is_own_module(module.__name__)
        ]
        for module in modules:
            for name in TIME_ORDERED_UUIDS:
                function = module.__dict__.get(name)
                if isinstance(function, types.FunctionType) and function.__module__ == module.__name__:
                    self.time_ordered.setdefault(id(function), _time_ordered(function))
        fakes = {**_FAKES, **self.time_ordered}
        found = []
        for module in modules:
            classes = _DATETIME_FAKES if module.__name__ == "datetime" or not _is_stdlib(module) else {}
            for name, value in list(module.__dict__.items()):
                fake = fakes.get(id(value)) or classes.get(id(value))
                if fake is not None:
                    found.append((module.__dict__, name, value, fake))
        return found


def _is_own_module(name: str) -> bool:
    """tla-py's own modules, which read the real clock; a loaded model (tla_py_model_x) is code under check."""
    return name == "tla_py" or name.startswith("tla_py.")


def _is_stdlib(module: types.ModuleType) -> bool:
    path = getattr(module, "__file__", None)
    return path is None or (path.startswith(STDLIB) and "site-packages" not in path)


_bindings = _Bindings()
_depth = 0


@contextlib.contextmanager
def applied(*, has_datetimes: bool = True) -> Iterator[None]:
    """Make the clock, randomness and ids deterministic, and threads refused, while the block runs.

    Without has_datetimes the datetime classes stay real: a library that looks one up in the block keeps what it finds.
    """
    global _depth
    if _depth:
        _depth += 1
        try:
            yield
        finally:
            _depth -= 1
        return
    bindings = [found for found in _bindings.current() if has_datetimes or id(found[2]) not in _DATETIME_FAKES]
    for namespace, name, _real, fake in bindings:
        namespace[name] = fake
    random.Random.seed = _seed  # type: ignore[method-assign]
    threading.Thread.start = _thread_start  # type: ignore[method-assign]
    concurrent.futures.ThreadPoolExecutor.submit = _submit  # type: ignore[method-assign]
    asyncio.Queue.join = _join  # type: ignore[method-assign]
    asyncio.Queue.task_done = _task_done  # type: ignore[method-assign]
    _depth = 1
    try:
        yield
    finally:
        _depth = 0
        asyncio.Queue.task_done = _REAL_TASK_DONE  # type: ignore[method-assign]
        asyncio.Queue.join = _REAL_JOIN  # type: ignore[method-assign]
        concurrent.futures.ThreadPoolExecutor.submit = _REAL_SUBMIT  # type: ignore[method-assign]
        threading.Thread.start = _REAL_THREAD_START  # type: ignore[method-assign]
        random.Random.seed = _REAL_SEED  # type: ignore[method-assign]
        for namespace, name, real, _fake in bindings:
            namespace[name] = real


def take_refusal() -> BaseException | None:
    """The refusal (a thread started) raised inside the last step, which the code under check may have caught."""
    refused, streams.refused = streams.refused, None
    return refused

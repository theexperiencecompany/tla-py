"""Run one of a project's own tests again, up to a call it makes, and perform a scene with that call instead.

A test sets up real objects that no copy could stand for: a pool with its fake client, an open connection, a lock
someone holds. So nothing is copied: each run starts the test from the beginning, on an event loop of its own, and at
the chosen call hands over to a scene, such as that call and another one at once. In a scene the stage decides when
each stand-in answers (stand_ins.py) and when another call arrives. Ready tasks run first in, first out, as asyncio
runs them. Time, tla-py's logical clock, passes only when nothing else can happen and a call of the scene waits for it.
"""

import asyncio
import contextlib
import contextvars
import functools
import inspect
import signal
import sys
import threading
import time
import types
import warnings
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from unittest import mock

from tla_py import determinism
from tla_py.determinism import CLOCK_EPOCH, clock, streams
from tla_py.fingerprint import stored
from tla_py.loop import SLEEP_CALLBACK
from tla_py.stand_ins import pausing

# How long an answer that is really on its way, from a socket on this machine say, is waited for: while something
# else can happen, and before it is said that nothing ever will.
REAL_WAIT_SECONDS = 0.05
LAST_WAIT_SECONDS = 1.0
# Logical time is a large number, so a timer's moment is met only a little past it.
LATER = 1e-6
# A scene that goes on longer than this never ends: a task that polls, or a heartbeat.
MAX_ROUNDS = 2_000
MAX_TIMERS = 40


class SceneEnd(BaseException):
    """The scene is over, and the rest of the test is of no interest. A BaseException, so the test can't catch it."""


class StuckError(BaseException):
    """Every task of the test waits for something that never comes."""


@dataclass(frozen=True)
class Call:
    """A call a test makes itself on the code under check."""

    index: int
    name: str
    receiver: object
    function: Callable[..., object]
    arguments: tuple[object, ...]
    keywords: dict[str, object]

    def make(self) -> object:
        return self.function(*self.arguments, **self.keywords)


@dataclass(eq=False)
class Moment:
    """Something from outside that may happen now: a stand-in answers, or another call arrives."""

    label: str
    happen: Callable[[], object]
    # The call that waits to reach a stand-in, and the stand-in; empty for any other moment.
    role: str = ""
    name: str = ""
    # Makes the stand-in raise this error, in place of doing its work.
    fail: Callable[[BaseException], object] | None = None


Scene = Callable[["Stage", Call], Awaitable[None]]
# The call of the scene the running task works for; a task the code starts inherits it. Empty for the test's own.
acting: contextvars.ContextVar[str] = contextvars.ContextVar("acting", default="")


@dataclass
class Stage:
    """One run of a test: the calls it made, and what happened in the scene performed at one of them."""

    test_files: set[str]
    # The folder the code under check lives in.
    own_root: str
    scene: Scene | None = None
    at: int = -1
    # How long to wait before the scene, for a server that goes by the real time.
    delay: float = 0.0
    # Which moment to pick at each choice; the first one past its end.
    choices: tuple[int, ...] = ()
    calls: list[Call] = field(default_factory=list)
    # The calls that gave something to wait for.
    awaited: set[int] = field(default_factory=set)
    is_performing: bool = False
    # The stand-ins the scene's calls asked.
    stand_ins: list[str] = field(default_factory=list)
    # The objects some call gave back itself, to add the next call to: one user builds them.
    built: list[object] = field(default_factory=list)
    # Another task of the test used the scene's object meanwhile, so what happened is not the scene's doing alone.
    is_disturbed: bool = False
    moments: list[Moment] = field(default_factory=list)
    # How many moments each choice had, and what happened, in order.
    options: list[int] = field(default_factory=list)
    story: list[str] = field(default_factory=list)
    # Asked before each moment, and, with True, before each wait for a real answer; True when it did something instead.
    interrupt: Callable[[bool], bool] | None = None
    # Asked in turn once only time can go on: True when that was what it waited for, False to let time pass.
    on_quiet: list[Callable[[], bool]] = field(default_factory=list)
    # Told once, when nothing is left to wait for.
    on_idle: Callable[[], object] | None = None
    rounds: int = 0
    timers: int = 0
    # Set once the run took too long: asyncio swallows what is raised inside a callback.
    is_out_of_time: bool = False

    def made(self, call: Call) -> object:
        """What a test gets for a call of its own: the call, or the scene when it is the chosen one."""
        self.calls.append(call)
        if self.scene is not None and call.index == self.at:
            return self._perform(call)
        result = call.make()
        if result is call.receiver:
            self.built.append(result)
        elif inspect.isawaitable(result):
            self.awaited.add(call.index)
        return result

    async def _perform(self, call: Call) -> None:
        time.sleep(self.delay)
        self.is_performing = True
        try:
            # What other tasks of the test are about to do comes first, or it would come in the middle.
            await self.quiet()
            await self.scene(self, call)  # type: ignore[misc]
        finally:
            self.is_performing = False
            self.moments.clear()
        raise SceneEnd

    async def pause_stand_in(self, stand_in: object, name: str, *, is_done: bool) -> None:
        """Hold a stand-in until the scene lets it go on, but for one that stands for the project's own code."""
        if self.is_performing and not _is_own_code(stand_in, self.calls[self.at].receiver):
            self.stand_ins += [name] * (bool(acting.get()) and not is_done)
            await self.pause(name, is_done=is_done)

    async def pause(self, name: str, *, is_done: bool) -> None:
        """Hold an answer until the scene lets it go on; outside a scene it comes at once, as in the test."""
        role = acting.get()
        if not self.is_performing or not role:
            return
        waiting = asyncio.get_running_loop().create_future()

        def go_on() -> None:
            waiting.done() or waiting.set_result(None)

        def fail(error: BaseException) -> None:
            waiting.done() or waiting.set_exception(error)

        if is_done:
            self.moments.append(Moment(f"{name} answers {role}", go_on))
        else:
            self.moments.append(Moment(f"{role} reaches {name}", go_on, role, name, fail))
        await waiting

    async def quiet(self) -> None:
        """Wait until every stand-in has answered and no task is ready."""
        still = asyncio.get_running_loop().create_future()

        def is_quiet() -> bool:
            still.done() or still.set_result(None)
            return True

        self.on_quiet.append(is_quiet)
        await still

    def next_moment(self) -> bool:
        """Let one moment happen, the one this run's choices name; False when there is none."""
        if self.interrupt is not None and self.interrupt(False):
            return True
        if not self.moments:
            return False
        picked = 0
        if len(self.moments) > 1:
            position = len(self.options)
            self.options.append(len(self.moments))
            picked = self.choices[position] if position < len(self.choices) else 0
        moment = self.moments.pop(min(picked, len(self.moments) - 1))
        self.story.append(moment.label)
        moment.happen()
        return True


_current: Stage | None = None


class StageLoop(asyncio.SelectorEventLoop):
    """asyncio's own loop on the logical clock, which asks the stage what happens next once no task is ready."""

    def __del__(self) -> None:
        # A run that was cut short leaves its loop open, which is no news about the test.
        if not self.is_closed():
            self.close()

    def time(self) -> float:
        return clock.elapsed()

    def run_in_executor(
        self, executor: object, function: Callable[..., object], *arguments: object
    ) -> asyncio.Future[object]:
        """Run it here, as tla-py doesn't interleave threads; the loop itself looks up host names this way."""
        return self.create_task(_in_thread(functools.partial(function, *arguments)))

    def _run_once(self) -> None:
        if _current is not None and _current.is_out_of_time:
            raise StuckError("the test took too long")
        stage = _current if _current is not None and _current.is_performing else None
        self._count(stage)
        while not self._ready and not self._has_news(stage):  # type: ignore[attr-defined]
            self._count(stage)
        super()._run_once()  # type: ignore[misc]

    def _count(self, stage: Stage | None) -> None:
        if stage is None:
            return
        stage.rounds += 1
        if stage.rounds == MAX_ROUNDS:
            _tell_idle(stage)
        elif stage.rounds > 2 * MAX_ROUNDS:
            raise StuckError("the scene never ends")

    def _has_news(self, stage: Stage | None) -> bool:
        """Wait for a real answer, else the scene's next moment, else the next timer; True once asyncio can go on."""
        selector = self._selector  # type: ignore[attr-defined]
        # Before looking whether the answer is there already, which depends on how fast it came.
        if self.has_sockets and stage is not None and stage.interrupt is not None and stage.interrupt(True):
            return False
        if selector.select(0):
            return True
        if stage is not None and stage.next_moment():
            return False
        if self.has_sockets and selector.select(REAL_WAIT_SECONDS):
            return True
        if stage is not None and stage.on_quiet and stage.on_quiet[0]():
            stage.on_quiet.pop(0)
            return False
        due = self._pending_timers()
        if stage is not None and _is_set_by_the_scene(due):
            stage.timers += 1
        elif stage is not None:
            # Time that only something else waits for would end connections and locks held for just so long.
            due = []
        if due and (stage is None or stage.timers <= MAX_TIMERS):
            clock.advance_to(max(clock.now(), CLOCK_EPOCH + min(timer.when() for timer in due) + LATER))
            return True
        if self.has_sockets and selector.select(LAST_WAIT_SECONDS):
            return True
        _tell_idle(stage)
        return False

    @property
    def has_sockets(self) -> bool:
        """Whether a real answer may come; the loop's own wake-up socket is always there."""
        return len(self._selector.get_map()) > 1  # type: ignore[attr-defined]

    def is_sleeping(self, role: str) -> bool:
        """Whether a task working for this call of the scene sleeps, and so waits for nothing but time."""
        return any(timer._callback is SLEEP_CALLBACK and _set_by(timer) == role for timer in self._pending_timers())

    def _pending_timers(self) -> list[asyncio.TimerHandle]:
        return [timer for timer in self._scheduled if not timer.cancelled()]  # type: ignore[attr-defined]


def _set_by(timer: asyncio.TimerHandle) -> str:
    """The call of the scene that set a timer, which keeps the context it was set in; empty for any other."""
    return timer._context.get(acting) or ""  # type: ignore[attr-defined]


def _is_set_by_the_scene(timers: list[asyncio.TimerHandle]) -> bool:
    return any(_set_by(timer) for timer in timers)


def _tell_idle(stage: Stage | None) -> None:
    if stage is None or stage.on_idle is None:
        raise StuckError("the test waits for something that never comes")
    told, stage.on_idle = stage.on_idle, None
    told()


def _is_own_code(stand_in: object, receiver: object) -> bool:
    """Whether a mock stands for a private method, or for a method of the very object: no part of the outside world."""
    if not isinstance(stand_in, mock.NonCallableMock):
        return False
    held = stored(receiver, "__dict__")
    names = [name for name, value in held.items() if value is stand_in] if isinstance(held, dict) else []
    return (stand_in._mock_name or "").startswith("_") or any(hasattr(type(receiver), name) for name in names)


async def _in_thread(function: functools.partial[object]) -> object:
    name = getattr(function.func, "__qualname__", "a call in a thread")
    if _current is not None:
        await _current.pause(name, is_done=False)
    result = function()
    if _current is not None:
        await _current.pause(name, is_done=True)
    return result


@contextlib.contextmanager
def _using_policies() -> Iterator[None]:
    """Let the block name asyncio's loop policies: Python 3.14 warns of them, and still asks them for each new loop.

    A project may take every warning for an error.
    """
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        yield


with _using_policies():

    class _StagePolicy(asyncio.DefaultEventLoopPolicy):  # type: ignore[misc]
        """Makes every event loop of a test a stage loop, whichever pytest plugin asks for it."""

        _loop_factory = StageLoop


def _wait_alone(wait: Callable[..., bool]) -> Callable[..., bool]:
    """threading.Condition.wait, behind an Event and a Queue too, for a program whose threads were refused."""

    def alone(condition: threading.Condition, timeout: float | None = None) -> bool:
        if threading.active_count() > 1:
            return wait(condition, timeout)
        if timeout is None:
            raise StuckError("the test waits for another thread, and tla-py starts none")
        return False

    return alone


@contextlib.contextmanager
def on_stage(stage: Stage) -> Iterator[None]:
    """Run the block, one test, with this stage in charge of its loop, its clock and its stand-ins."""
    global _current
    clock.reset()
    streams.reset()
    with _using_policies():
        outer = asyncio.get_event_loop_policy()
        # A policy of its own: one remembers that a loop was made and closed.
        asyncio.set_event_loop_policy(_StagePolicy())
    _current = stage
    wait = threading.Condition.wait
    threading.Condition.wait = _wait_alone(wait)  # type: ignore[method-assign]
    try:
        with determinism.applied(has_datetimes=False), pausing(stage.pause_stand_in):
            yield
    finally:
        threading.Condition.wait = wait  # type: ignore[method-assign]
        _current = None
        determinism.take_refusal()
        with _using_policies():
            asyncio.set_event_loop_policy(outer)


@contextlib.contextmanager
def time_limit(stage: Stage, seconds: float, wait_seconds: float) -> Iterator[None]:
    """End a run that never ends, by the processor time it uses or else the time it waits; Windows has no such timer."""
    if not hasattr(signal, "SIGPROF"):
        yield
        return

    def stop(*_: object) -> None:
        stage.is_out_of_time = True
        raise StuckError("the test took too long")

    limits = {signal.SIGPROF: (signal.ITIMER_PROF, seconds), signal.SIGALRM: (signal.ITIMER_REAL, wait_seconds)}
    outer = {number: signal.signal(number, stop) for number in limits}
    try:
        for timer, limit in limits.values():
            # Once more every second, as code under check may catch the first.
            signal.setitimer(timer, limit, 1.0)
        yield
    finally:
        for number, (timer, _) in limits.items():
            signal.setitimer(timer, 0)
            signal.signal(number, outer[number])


def watched(function: types.FunctionType) -> Callable[..., object]:
    """A method that tells the stage of each call a test makes itself, and is the plain method for any other caller."""

    @functools.wraps(function)
    def call(receiver: object, /, *arguments: object, **keywords: object) -> object:
        stage = _current
        if stage is None or sys._getframe(1).f_code.co_filename not in stage.test_files:
            return function(receiver, *arguments, **keywords)
        if stage.is_performing:
            stage.is_disturbed |= receiver is stage.calls[stage.at].receiver and not acting.get()
            return function(receiver, *arguments, **keywords)
        name = f"{type(receiver).__name__}.{function.__name__}"
        bound = functools.partial(function, receiver)
        return stage.made(Call(len(stage.calls), name, receiver, bound, arguments, keywords))

    return inspect.markcoroutinefunction(call) if inspect.iscoroutinefunction(function) else call

"""tla-py's own event loop: real asyncio runs on it, but nothing runs until the checker picks it.

Every task the code under check creates (create_task, gather, TaskGroup, anyio task groups) is a
task here, and a task that is ready to run waits until the search picks it. Callbacks that are not a
task's step (a future's done callbacks, gather's bookkeeping) run in order right after the step that
scheduled them, since they run no code under check of their own. Time is tla-py's logical clock, so
a timer (asyncio.timeout, wait_for, call_later) fires only when the checker moves time to it.
"""

import asyncio
import contextlib
import heapq
import sys
import threading
import types
from collections.abc import Callable, Iterator

from tla_py.copying import never_copied, shown_when_alive
from tla_py.determinism import clock, streams
from tla_py.guard import time_limit
from tla_py.realcode import EnvironmentDeclarationError

# A callback that keeps scheduling callbacks would hang a step; real code settles in far fewer.
MAX_CALLBACKS_PER_STEP = 100_000
MAX_CLOSE_ROUNDS = 1_000
SLEEP_CALLBACK = asyncio.futures._set_result_unless_cancelled  # type: ignore[attr-defined]


class CheckedLoop(asyncio.BaseEventLoop):
    """An event loop the checker drives one handle at a time, on the logical clock."""

    def __init__(self) -> None:
        super().__init__()
        self.set_task_factory(self._create_task)
        self.on_task_created: Callable[[asyncio.Task], None] | None = None
        # The errors asyncio reported from callbacks, which a callback's caller can't see.
        self.callback_errors: list[BaseException] = []
        # Names the stream of random numbers a handle's code draws from: its task's, or the callbacks'.
        self.stream_name: Callable[[asyncio.Task | None], str] = _callbacks_stream
        # Every async generator the code started, held so the collector never finalizes one at a random moment.
        self.async_generators: list[types.AsyncGeneratorType] = []
        self.created = 0
        # The order timers were set in, by the timer's address: two due at once fire in either order, told apart by it.
        self.timer_numbers: dict[int, int] = {}

    def time(self) -> float:
        return clock.now()

    def task(self, coro: object, **options: object) -> asyncio.Task:
        """A task whose hash is the order it was created in, so a set of tasks iterates the same on every replay."""
        task = CheckedTask(coro, order=self.created, loop=self, **options)
        self.created += 1
        return task

    def create_future(self) -> asyncio.Future:
        """A future that a set keeps in the same order on every replay."""
        return CheckedFuture(loop=self)

    def _create_task(self, loop: asyncio.AbstractEventLoop, coro: object, **options: object) -> asyncio.Task:
        task = self.task(coro, **options)
        if self.on_task_created is not None:
            self.on_task_created(task)
        return task

    def call_at(self, when: float, callback: object, *arguments: object, context: object = None) -> asyncio.TimerHandle:
        timer = super().call_at(when, callback, *arguments, context=context)  # type: ignore[arg-type]
        self.timer_numbers[id(timer)] = len(self.timer_numbers)
        return timer

    def _write_to_self(self) -> None:
        """call_soon_threadsafe wakes a selector; this loop has none, the checker runs what is ready."""

    def call_exception_handler(self, context: dict[str, object]) -> None:
        error = context.get("exception")
        if "handle" in context and isinstance(error, BaseException):
            self.callback_errors.append(error)

    def reset(self) -> None:
        """Forget every callback and timer, and close every async generator, for the next replay."""
        with self.running():
            while self.async_generators:
                close_async_generator(self.async_generators.pop())
        self._ready.clear()  # type: ignore[attr-defined]
        self._scheduled.clear()  # type: ignore[attr-defined]
        self.created = 0
        self.timer_numbers.clear()
        self.callback_errors.clear()

    # --------------------------------------------------------------- running

    @contextlib.contextmanager
    def running(self) -> Iterator[None]:
        """Make this the running loop of the current thread while code under check runs."""
        outer = asyncio.events._get_running_loop()
        hooks = sys.get_asyncgen_hooks()
        asyncio.events._set_running_loop(self)
        sys.set_asyncgen_hooks(firstiter=self.async_generators.append, finalizer=_never_finalized)
        self._thread_id = threading.get_ident()
        try:
            yield
        finally:
            self._thread_id = None
            sys.set_asyncgen_hooks(*hooks)
            asyncio.events._set_running_loop(outer)

    def run_handle(self, handle: asyncio.Handle) -> None:
        """Run one ready handle now, then every callback it scheduled that is not a task's step."""
        self._ready.remove(handle)  # type: ignore[attr-defined]
        with self.running():
            with streams.of(self.stream_name(task_of(handle))), time_limit():
                try:
                    handle._run()  # type: ignore[attr-defined]
                except SystemExit:
                    # asyncio stores it on the task, which the engine reads, and raises it to stop the program too.
                    if task_of(handle) is None:
                        raise
            self.run_callbacks()

    def fire(self, timer: asyncio.TimerHandle) -> None:
        """Move time to a timer and run it, as the loop would once nothing else is ready."""
        self._scheduled.remove(timer)  # type: ignore[attr-defined]
        heapq.heapify(self._scheduled)  # type: ignore[attr-defined]
        timer._scheduled = False  # type: ignore[attr-defined]
        if timer.when() > clock.moment:
            clock.advance_to(timer.when())
        with self.running():
            with streams.of(self.stream_name(None)):
                timer._run()  # type: ignore[attr-defined]
            self.run_callbacks()

    def run_callbacks(self) -> None:
        """Run ready callbacks that are no task's step, in the order they were scheduled."""
        for _ in range(MAX_CALLBACKS_PER_STEP):
            handle = next((handle for handle in self._ready if task_of(handle) is None), None)  # type: ignore[attr-defined]
            if handle is None:
                return
            self._ready.remove(handle)  # type: ignore[attr-defined]
            if not handle.cancelled():
                with streams.of(self.stream_name(None)):
                    handle._run()  # type: ignore[attr-defined]
        raise EnvironmentDeclarationError(
            f"callbacks kept scheduling callbacks for {MAX_CALLBACKS_PER_STEP:,} rounds without a task running"
        )

    # ----------------------------------------------------------------- reading

    def ready_handle(self, task: asyncio.Task) -> asyncio.Handle | None:
        """The handle that runs a task's next step, when the task is ready."""
        return next(
            (handle for handle in self._ready if task_of(handle) is task and not handle.cancelled()),  # type: ignore[attr-defined]
            None,
        )

    def sleep_timer(self, future: object) -> asyncio.TimerHandle | None:
        """The timer that ends an asyncio.sleep waiting on this future."""
        return next(
            (
                timer
                for timer in self._scheduled  # type: ignore[attr-defined]
                if timer._callback is SLEEP_CALLBACK
                and timer._args
                and timer._args[0] is future
                and not timer.cancelled()
            ),
            None,
        )

    def timers(self) -> list[asyncio.TimerHandle]:
        """Every timer still to fire that is no asyncio.sleep, earliest first."""
        pending = [timer for timer in self._scheduled if not timer.cancelled()]  # type: ignore[attr-defined]
        return sorted(
            (timer for timer in pending if timer._callback is not SLEEP_CALLBACK),
            key=lambda timer: (timer.when(), self.timer_numbers[id(timer)]),
        )

    def sleeps(self) -> list[tuple[float, object]]:
        """When each asyncio.sleep ends, and the future it waits on."""
        return [
            (timer.when(), timer._args[0])  # type: ignore[attr-defined]
            for timer in self._scheduled  # type: ignore[attr-defined]
            if timer._callback is SLEEP_CALLBACK and not timer.cancelled()
        ]

    def due_timers(self) -> list[asyncio.TimerHandle]:
        """The timers that may fire next: the earliest, once no task is ready and no shorter sleep is left."""
        timers = self.timers()
        if not timers or any(task_of(handle) is not None for handle in self._ready if not handle.cancelled()):  # type: ignore[attr-defined]
            # Time moves only while no task is ready: the code under check takes no time to run.
            return []
        first = timers[0].when()
        if any(when < first for when, _future in self.sleeps()):
            return []
        return [timer for timer in timers if timer.when() == first]

    def wake_sleeper(self, future: asyncio.Future) -> bool:
        """End an asyncio.sleep early, as the checker lets a sleep end at any moment; False if it may not yet.

        A sleep may end only while no timer is due before it, so a timeout never fires before a shorter sleep.
        """
        timer = self.sleep_timer(future)
        if timer is None:
            return False
        timers = self.timers()
        if timers and timers[0].when() < timer.when():
            return False
        result = timer._args[1]  # type: ignore[attr-defined]
        timer.cancel()
        with self.running():
            SLEEP_CALLBACK(future, result)
        return True


class CheckedTask(asyncio.Task):  # type: ignore[misc]
    """An asyncio task hashed by its creation order instead of its address.

    asyncio.wait returns a set of tasks, and code iterates it; with address hashes its order changes on every
    replay. Equality stays identity, as for any task.
    """

    def __init__(self, coro: object, *, order: int, **options: object) -> None:
        # First, as asyncio's own set of tasks hashes a new task.
        self.order = order
        super().__init__(coro, **options)  # type: ignore[arg-type]

    def __hash__(self) -> int:
        return self.order


class CheckedFuture(asyncio.Future):  # type: ignore[misc]
    """An asyncio future for the sets code hands to asyncio.wait, which would keep them in the order of their addresses.

    All have one hash, so a set keeps them in the order they were put in. By creation order, as for tasks, it would
    also go by how many futures there were before, which a state doesn't say.
    """

    def __hash__(self) -> int:
        return 0


shown_when_alive(CheckedTask, CheckedFuture)
never_copied(CheckedLoop)


def close_async_generator(generator: types.AsyncGeneratorType) -> None:
    """Run an async generator's finally blocks now, as a discarded replay ends; what they raise is no finding."""
    if generator.ag_frame is None:
        return
    closing = generator.aclose()
    try:
        closing.send(None)
        for _ in range(MAX_CLOSE_ROUNDS):
            closing.throw(GeneratorExit)
    except (GeneratorExit, StopIteration, StopAsyncIteration):
        return
    except BaseException:
        # An error raised while unwinding ends it; how a discarded replay unwinds is no finding.
        return


def _never_finalized(generator: types.AsyncGeneratorType) -> None:
    """The loop holds every async generator until its replay ends, so the collector never reaches one."""


def _callbacks_stream(_task: asyncio.Task | None) -> str:
    return "<callbacks>"


def task_of(handle: asyncio.Handle) -> asyncio.Task | None:
    """The task whose step a ready handle runs, or None for a plain callback."""
    owner = getattr(handle._callback, "__self__", None)  # type: ignore[attr-defined]
    return owner if isinstance(owner, asyncio.Task) else None

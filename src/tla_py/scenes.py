"""What every scene is made of: its calls, how each one ends, and the wait until nothing more happens."""

import asyncio
import contextlib
import enum
import inspect
import re
import types
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass

from tla_py.determinism import LIBRARY_DIRECTORIES
from tla_py.display import show
from tla_py.raising import is_raised_by_statement
from tla_py.shape import PLAIN, shape
from tla_py.stage import Call, Stage, acting

SHOWN_ANSWER = 160
RAISES = "raises "
# How asyncio's streams and Python's generators say that.
ONE_USER = ("another coroutine", "already running")
# How a client says its connection is gone.
CUT_OFF = re.compile(r"clos|disconnect|not connected", re.IGNORECASE)
# How the errors are named that say an object's calls came in an order its protocol doesn't have.
OUT_OF_TURN = re.compile(r"Protocol|Unexpected|InvalidState|IllegalState")
# What Python says of a coroutine that is awaited once more, as a task could be.
NO_TASK = ("awaited coroutine", "awaited already")
ADDRESS = re.compile(r" at 0x[0-9a-f]+")


class Told(enum.Enum):
    """What stands for an answer that is no value."""

    # The call still waits.
    WAITS = enum.auto()
    # The project's code refused it, or Python did, as the object takes one user at a time.
    REFUSES = enum.auto()
    IS_BUSY = enum.auto()
    # The connection it was made over is gone, and it says so.
    IS_CUT_OFF = enum.auto()


@dataclass(frozen=True)
class Answer:
    """How one call ended, to compare and to print."""

    shape: object
    said: str
    is_waiting: bool
    # It waits for a lock.
    is_locked_out: bool
    # The project's code refused it, with an error of its own.
    is_refusal: bool
    # An error that is none of those Told names: something broke.
    is_broken: bool
    is_cut_off: bool
    # The test's stand-in can't be asked twice, so the answer is none of the code's.
    is_unfaithful: bool
    # It gave the very object it was made on, as the calls of an object meant for one user do.
    is_itself: bool
    # It says the object's calls came out of turn, which is one user's to keep.
    is_out_of_turn: bool

    @property
    def is_error(self) -> bool:
        return self.said.startswith(RAISES)


@dataclass(frozen=True)
class End:
    """How a scene ended."""

    answers: tuple[Answer, ...]
    # The answers in one shape: two calls that got the same object differ from two that each got one.
    together: object
    # Whether two calls got one and the same object.
    is_shared: bool

    @property
    def is_unfaithful(self) -> bool:
        return any(answer.is_unfaithful for answer in self.answers)

    @property
    def is_broken(self) -> bool:
        return any(answer.is_broken for answer in self.answers)


@dataclass
class Making:
    """One call of a scene. The test's own is made in the test's task, and another user's in a task of its own."""

    director: "Director"
    call: Call
    # What the story calls it, as in "the second call".
    role: str
    gave: object = Told.WAITS
    is_over: bool = False
    task: asyncio.Task[None] | None = None
    on_over: Callable[[], object] | None = None

    async def make(self) -> None:
        acting.set(self.role)
        try:
            result = self.call.make()
            self.gave = await result if inspect.isawaitable(result) else result
        except BaseException as error:
            self.gave = error
            if self.director.is_stopped:
                raise
        self.is_over = True
        if self.on_over is not None:
            self.on_over()

    def start(self) -> None:
        self.task = asyncio.get_running_loop().create_task(self.make())

    async def over(self) -> None:
        """Wait until it has ended."""
        if not self.is_over:
            ended = asyncio.get_running_loop().create_future()
            self.on_over = lambda: ended.set_result(None)
            await ended

    def _waiting_code(self) -> Iterator[tuple[types.CodeType, object]]:
        """The code that waits, from the call inwards, each with the object it is a method of, if any."""
        task = self.task or self.director.task
        waiting: object = None if task is None else task.get_coro()
        is_inside = False
        while isinstance(waiting, types.CoroutineType):
            if is_inside and waiting.cr_frame is not None:
                yield waiting.cr_code, waiting.cr_frame.f_locals.get("self")
            is_inside = is_inside or waiting.cr_code is Making.make.__code__
            waiting = waiting.cr_await

    def waits_in(self, files: set[str]) -> bool:
        """Whether it waits for something that code of these files waits for: a stand-in that has run dry."""
        return any(code.co_filename in files for code, _ in self._waiting_code())

    def is_locked_out(self) -> bool:
        """Whether it waits to be let in, and not for something to come."""
        return any(isinstance(owner, asyncio.Lock | asyncio.Semaphore) for _, owner in self._waiting_code())

    def drop(self) -> None:
        """Let go of a call that may still wait, as the scene is over."""
        if self.task is not None:
            self.task.cancel()


class Director:
    """Runs one scene: the calls that count in it, what to do when nothing more happens, and how it ended."""

    def __init__(self, stage: Stage) -> None:
        self.stage = stage
        self.counted: Sequence[Making] = ()
        self.end: End | None = None
        self.is_stopped = False
        self.task = asyncio.current_task()

    def stop(self) -> None:
        """Nothing more happens: note how things stand, and take the test's task out of its wait."""
        self.note()
        self.is_stopped = True
        if self.task is not None:
            self.task.cancel()

    @contextlib.contextmanager
    def until_the_end(self) -> Iterator[None]:
        """Run the scene's steps; it ends with them, or sooner when nothing more happens."""
        with contextlib.suppress(asyncio.CancelledError):
            yield
        self.note()

    def once_it_rests(self, making: Making, then: Callable[[], object]) -> None:
        """Do something once a call has ended and all is quiet, or once it waits for more than time to pass.

        Time stands still for that: letting it run would end connections and locks that are only held for so long.
        """

        def is_at_rest() -> bool:
            if not making.is_over and asyncio.get_running_loop().is_sleeping(making.role):  # type: ignore[attr-defined]
                return False
            then()
            return True

        self.stage.on_quiet.append(is_at_rest)

    async def ended_or_waits(self, making: Making) -> bool:
        """Start another user's call, and say whether it ended or waits for something."""
        rest = asyncio.get_running_loop().create_future()
        self.once_it_rests(making, lambda: rest.set_result(None))
        making.start()
        await rest
        return making.is_over

    def note(self) -> None:
        """Note how the scene ended, the first time this is called."""
        if self.end is None:
            answers = tuple(self._answer(making) for making in self.counted)
            objects = [id(making.gave) for making in self.counted if not isinstance(making.gave, (Told, *PLAIN))]
            is_shared = len(set(objects)) < len(objects)
            self.end = End(answers, shape(tuple(map(self._told, self.counted))), is_shared)

    def _told(self, making: Making) -> object:
        """What it gave, to compare: which of the project's refusals a call gets says little, so they are as one."""
        gave = making.gave
        if isinstance(gave, Exception):
            if any(words in str(gave) for words in ONE_USER):
                return Told.IS_BUSY
            if isinstance(gave, ConnectionError | EOFError) or CUT_OFF.search(f"{type(gave).__name__} {gave}"):
                return Told.IS_CUT_OFF
            if is_own_file(_raised_in(gave), self.stage.own_root) and is_raised_by_statement(gave):
                return Told.REFUSES
        return gave

    def _answer(self, making: Making) -> Answer:
        gave, told = making.gave, self._told(making)
        is_cut_off = told is Told.IS_CUT_OFF
        is_broken = isinstance(told, Exception)
        said = _said(gave)
        is_unfaithful = (
            _is_unfaithful(gave, self.stage.test_files)
            if isinstance(gave, BaseException)
            else gave is Told.WAITS and making.waits_in(self.stage.test_files)
        )
        is_itself = gave is making.call.receiver
        is_out_of_turn = isinstance(gave, Exception) and OUT_OF_TURN.search(type(gave).__name__) is not None
        is_waiting = gave is Told.WAITS
        is_locked_out = is_waiting and making.is_locked_out()
        return Answer(
            shape(told),
            said,
            is_waiting,
            is_locked_out,
            told is Told.REFUSES,
            is_broken,
            is_cut_off,
            is_unfaithful,
            is_itself,
            is_out_of_turn,
        )


def is_own_file(file: str, own_root: str) -> bool:
    """Whether a file is the project's: its folder may hold the libraries it uses too."""
    return file.startswith(own_root) and not file.startswith(LIBRARY_DIRECTORIES)


def _is_unfaithful(error: BaseException, test_files: set[str]) -> bool:
    """Whether the test's own stand-in raised it as it has no second answer, or is a coroutine in a task's place."""
    if isinstance(error, asyncio.CancelledError):
        return False
    if _raised_in(error) in test_files or any(words in str(error) for words in NO_TASK):
        return True
    behind: BaseException | None = error
    while behind is not None:
        if isinstance(behind, StopAsyncIteration | StopIteration):
            return True
        behind = behind.__cause__
    return False


def _raised_in(error: BaseException) -> str:
    """The file whose code raised it."""
    trace: types.TracebackType | None = error.__traceback__
    while trace is not None and trace.tb_next is not None:
        trace = trace.tb_next
    return "" if trace is None else trace.tb_frame.f_code.co_filename


def _said(gave: object) -> str:
    if gave is Told.WAITS:
        return "never ends"
    if isinstance(gave, BaseException):
        detail = f": {gave}" if str(gave) else ""
        return f"{RAISES}{type(gave).__name__}{detail}"[:SHOWN_ANSWER]
    return f"gives {ADDRESS.sub('', show(gave))}"[:SHOWN_ANSWER]

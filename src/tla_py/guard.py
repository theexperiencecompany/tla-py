"""Stop code tla-py calls on its own from reaching the disk, the network or other processes, or never returning.

A class check calls every public method, and one of them may be Cache.clear() or Session.post(). Python announces
such operations to an audit hook before they happen, so the guard refuses them there and names the method.
"""

import contextlib
import io
import os
import signal
import sys
import threading
import time
import types
import warnings
from collections.abc import Iterator, Mapping
from dataclasses import dataclass

CALL_SECONDS = 2.0
STOP_AGAIN_SECONDS = 0.1
# What a call under check may end with. sys.exit() is the program's own way to stop, and must not stop tla-py.
CALL_ERRORS = (Exception, SystemExit)
_WRITES = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
_EFFECTS = {
    "it changes files": (
        "os.remove", "os.rename", "os.rmdir", "os.mkdir", "os.truncate", "os.link", "os.symlink", "os.chmod",
        "os.chown", "os.utime", "os.setxattr", "os.removexattr", "shutil.rmtree", "shutil.move", "shutil.copyfile",
        "shutil.copytree", "shutil.make_archive", "shutil.unpack_archive", "tempfile.mkstemp", "tempfile.mkdtemp",
    ),
    "it uses the network": (
        "socket.connect", "socket.bind", "socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr",
        "socket.sendto", "socket.sendmsg", "urllib.Request", "webbrowser.open",
    ),
    "it starts or signals a process": (
        "subprocess.Popen", "os.system", "os.exec", "os.fork", "os.forkpty", "os.posix_spawn", "os.spawn",
        "os.startfile", "os.kill", "os.killpg", "signal.pthread_kill", "pty.spawn",
    ),
    "it changes the process's environment or folder": ("os.putenv", "os.unsetenv", "os.chdir"),
    # It would go on after the guard is gone.
    "it starts a thread": ("_thread.start_new_thread", "_thread.start_joinable_thread"),
    "it waits for input": ("builtins.input",),
}  # fmt: skip
_REASONS = {event: reason for reason, events in _EFFECTS.items() for event in events}


class RefusedCallError(BaseException):
    """The guard stopped a call; a BaseException, so the code under check can't take it for an error of its own."""


@dataclass
class Guard:
    """What the guard refused last, and in which of the methods it watches."""

    names: Mapping[types.CodeType, str]
    method: str = ""
    reason: str = ""
    # The call that ran last, so a state tla-py can't copy afterwards is blamed on it.
    last: str = ""

    def refuse(self, reason: str) -> None:
        if not self.reason:
            self.method, self.reason = self._running(), reason
        raise RefusedCallError(self.reason)

    def _running(self) -> str:
        """The outermost watched method on the stack: the one tla-py called."""
        frame: types.FrameType | None = sys._getframe()
        found = ""
        while frame is not None:
            found = self.names.get(frame.f_code, found)
            frame = frame.f_back
        return found


class _InThread(threading.local):
    """A guard for one thread: a project's tests run threads of their own while tla-py guards the copies it makes."""

    guard: Guard | None = None


_in_thread = _InThread()
# The guard of the whole process: a call under check may hand its work to a thread that ran before.
_active: Guard | None = None
_is_installed = False


def _audit(event: str, arguments: tuple[object, ...]) -> None:
    guard = _in_thread.guard or _active
    if guard is None:
        return
    reason = _REASONS.get(event)
    if event == "open":
        if isinstance(arguments[0], int):
            # open(1) takes over the program's own output, and closes it when done.
            reason = "it takes over an open file by its number"
        else:
            reason = "it writes a file" if _is_write(arguments) else None
    elif event == "sqlite3.connect":
        reason = None if arguments[0] == ":memory:" else "it opens a database file"
    if reason is not None:
        guard.refuse(reason)


def _is_write(arguments: tuple[object, ...]) -> bool:
    _, mode, flags = arguments
    if isinstance(mode, str):
        return bool(set(mode) & set("wax+"))
    return isinstance(flags, int) and bool(flags & _WRITES)


def _standard_streams() -> dict[int, int]:
    """A second handle on each standard stream: Python announces no os.close(), so it can only be undone."""
    copies: dict[int, int] = {}
    for number in range(3):
        with contextlib.suppress(OSError):
            copies[number] = os.dup(number)
    return copies


def _reopen(copies: Mapping[int, int]) -> None:
    for number, held in copies.items():
        try:
            os.fstat(number)
        except OSError:
            os.dup2(held, number)
        with contextlib.suppress(OSError):
            os.close(held)


@contextlib.contextmanager
def guarded(names: Mapping[types.CodeType, str], *, only_this_thread: bool = False) -> Iterator[Guard]:
    """Refuse outside effects while the block runs; an audit hook can't be removed, so it is only switched off.

    Python announces opening a file, not each write: a file opened before the block can still be written to.
    """
    global _active, _is_installed
    if not _is_installed:
        sys.addaudithook(_audit)
        _is_installed = True
    # Importing a module inside a call would write its bytecode file.
    writes_bytecode, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    previous, guard = _in_thread.guard if only_this_thread else _active, Guard(names)
    if only_this_thread:
        _in_thread.guard = guard
    else:
        _active = guard
    streams = _standard_streams() if previous is None else {}
    try:
        yield guard
    finally:
        if only_this_thread:
            _in_thread.guard = previous
        else:
            _active = previous
        if previous is not None:
            # What ran last ran under the outer guard as well, which may have to say who is to blame.
            previous.last = guard.last or previous.last
        _reopen(streams)
        sys.dont_write_bytecode = writes_bytecode


@contextlib.contextmanager
def tentative() -> Iterator[None]:
    """Forget a refusal in the block, which runs a call ahead of its turn: it is refused again when it is due."""
    guard = _active
    if guard is None:
        yield
        return
    before = (guard.method, guard.reason, guard.last)
    try:
        yield
        if guard.reason and not before[1]:
            # The code under check swallowed the refusal.
            raise RefusedCallError(guard.reason)
    except BaseException:
        guard.method, guard.reason, guard.last = before
        raise


@contextlib.contextmanager
def time_limit(name: str = "", seconds: float = CALL_SECONDS) -> Iterator[None]:
    """Refuse a call that hasn't returned in time; elsewhere than a Unix main thread nothing can interrupt it."""
    guard = _in_thread.guard or _active
    if guard is not None and name:
        guard.last = name
    can_interrupt = hasattr(signal, "SIGALRM") and threading.current_thread() is threading.main_thread()
    if guard is None or not can_interrupt:
        yield
        return

    is_over = False

    def stop(*_: object) -> None:
        if not is_over:
            guard.refuse(f"{TOO_LONG} {seconds:g} seconds")

    previous = signal.signal(signal.SIGALRM, stop)
    started = time.monotonic()
    # Again and again until the call ends: a bare except: in it, as in Python's own traceback, swallows a refusal.
    left, interval = signal.setitimer(signal.ITIMER_REAL, seconds, STOP_AGAIN_SECONDS)
    if left and left < seconds:
        signal.setitimer(signal.ITIMER_REAL, left, STOP_AGAIN_SECONDS)
    try:
        yield
    finally:
        # First of all, before anything a late alarm could interrupt.
        is_over = True
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
        if left:
            # The timer this one interrupted goes on, due at once if its time has passed.
            signal.setitimer(signal.ITIMER_REAL, max(left - (time.monotonic() - started), 1e-6), interval)


# How the reason starts when a call was stopped for the time it took.
TOO_LONG = "it didn't return within"


class _Nowhere(io.StringIO):
    """A text file that keeps nothing: a search calls code that prints thousands of times."""

    def write(self, text: str) -> int:
        return len(text)


@contextlib.contextmanager
def silent() -> Iterator[None]:
    """Drop what the code under check prints or warns of: it would land in the middle of the report."""
    said = _Nowhere()
    with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said), warnings.catch_warnings():
        warnings.simplefilter("ignore")
        yield

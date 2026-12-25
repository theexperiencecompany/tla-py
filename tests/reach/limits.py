"""Time limits by the processor time used, so that a busy machine doesn't lower a score."""

import contextlib
import signal
from collections.abc import Callable, Iterator

# A call or a load that waits without using the processor is stopped after this many times its limit on the clock.
WAITING = 10


@contextlib.contextmanager
def processor_limit(seconds: float, stop: Callable[[], None]) -> Iterator[None]:
    """Call stop when the block has used this much processor time."""
    previous = signal.signal(signal.SIGPROF, lambda *_: stop())
    signal.setitimer(signal.ITIMER_PROF, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_PROF, 0)
        signal.signal(signal.SIGPROF, previous)


@contextlib.contextmanager
def deadline(seconds: float) -> Iterator[None]:
    """Raise TimeoutError in a block that uses this much processor time, or waits far longer."""

    def stop(*_: object) -> None:
        raise TimeoutError

    previous = signal.signal(signal.SIGALRM, stop)
    signal.setitimer(signal.ITIMER_REAL, seconds * WAITING)
    try:
        with processor_limit(seconds, stop):
            yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)

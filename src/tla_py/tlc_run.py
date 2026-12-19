"""Launch TLC: one worker for an exact breadth-first search, raced against several for a fast pass."""

import math
import os
import queue
import subprocess
import threading
import time
from pathlib import Path

from tla_py.tlc_jar import find_jar
from tla_py.translate import MODULE_NAME

WORKERS_ENVIRONMENT_VARIABLE = "TLA_PY_WORKERS"
# TLC's parallel search scales poorly on these models: 4 workers 1.6x, 8 workers 1.8x one worker's speed.
MAX_WORKERS = 8
# A model one worker checks in this long never pays for starting a second JVM.
RACE_AFTER_SECONDS = 2.0
PASSED_LINE = "Model checking completed. No error has been found."
# Lines TLC prints as it moves from one phase to the next, in order.
PHASE_MARKERS = (
    ("startup", "TLC2 Version"),
    ("parse", "Starting..."),
    ("init", "Finished computing initial states"),
)


class TlcLaunchError(Exception):
    """TLC's process could not be started or read."""


def search_workers() -> int:
    """TLC worker threads for the raced search: TLA_PY_WORKERS, else the idle cores up to MAX_WORKERS.

    The parallel run only pays when it has cores to itself: on a busy machine (a CI runner checking
    several models at once) its threads would slow the single worker that decides most verdicts.
    """
    configured = os.environ.get(WORKERS_ENVIRONMENT_VARIABLE)
    if configured:
        return int(configured)
    # Windows has no load average; there every core counts as idle.
    load = os.getloadavg()[0] if hasattr(os, "getloadavg") else 0.0
    idle = (os.cpu_count() or 1) - math.ceil(load) - 1
    return max(1, min(idle, MAX_WORKERS))


def search(java: str, directory: Path, options: tuple[str, ...] = ()) -> tuple[str, dict[str, float]]:
    """Run TLC on directory's module; return its output and the seconds each phase took.

    One worker searches breadth-first, so its counterexample is a shortest one and its state count
    at a bound is exact. Several workers finish a passing search sooner but may find a longer trace
    first. Both run at once: a pass from the parallel run is the answer, anything else is the
    single worker's. The parallel run starts only once the single one has run RACE_AFTER_SECONDS.
    """
    workers = search_workers()
    single = _Run(_command(java, directory, 1, options))
    finished: queue.Queue[_Run] = queue.Queue()
    single.notify(finished)
    if workers == 1 or _exits_within(finished, RACE_AFTER_SECONDS):
        return single.wait()
    parallel = _Run(_command(java, directory, workers, options))
    parallel.notify(finished)
    first = finished.get()
    if first is parallel and PASSED_LINE in parallel.output():
        single.kill()
        return parallel.wait()
    parallel.kill()
    return single.wait()


def _exits_within(finished: "queue.Queue[_Run]", seconds: float) -> bool:
    try:
        finished.get(timeout=seconds)
    except queue.Empty:
        return False
    return True


def _command(java: str, directory: Path, workers: int, options: tuple[str, ...] = ()) -> list[str]:
    return [
        java,
        "-XX:+UseParallelGC",
        "-cp",
        str(find_jar()),
        "tlc2.TLC",
        "-nowarning",
        "-workers",
        str(workers),
        "-noGenerateSpecTE",
        "-metadir",
        str(directory / f"states-{workers}"),
        *options,
        str(directory / f"{MODULE_NAME}.tla"),
    ]


class _Run:
    """One TLC process, its output read by a thread that stamps each phase marker."""

    def __init__(self, command: list[str]) -> None:
        self.started = time.monotonic()
        self.process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if self.process.stdout is None:
            raise TlcLaunchError("TLC started without an output pipe")
        self.stdout = self.process.stdout
        self.lines: list[str] = []
        self.marks: dict[str, float] = {}
        self.ended = 0.0
        self.listeners: list[queue.Queue[_Run]] = []
        self.lock = threading.Lock()
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self) -> None:
        for line in self.stdout:
            self.lines.append(line)
            for phase, marker in PHASE_MARKERS:
                if phase not in self.marks and line.startswith(marker):
                    self.marks[phase] = time.monotonic() - self.started
        self.process.wait()
        with self.lock:
            self.ended = time.monotonic() - self.started
            listeners = list(self.listeners)
        for listener in listeners:
            listener.put(self)

    def notify(self, listener: "queue.Queue[_Run]") -> None:
        """Put this run on listener once its process exits, at once if it already has."""
        with self.lock:
            if not self.ended:
                self.listeners.append(listener)
                return
        listener.put(self)

    def output(self) -> str:
        return "".join(self.lines)

    def kill(self) -> None:
        self.process.kill()
        self.wait()

    def wait(self) -> tuple[str, dict[str, float]]:
        self.reader.join()
        self.stdout.close()
        phases: dict[str, float] = {}
        previous = 0.0
        for phase, _marker in PHASE_MARKERS:
            if phase in self.marks:
                phases[phase] = self.marks[phase] - previous
                previous = self.marks[phase]
        phases["search"] = self.ended - previous
        return self.output(), phases

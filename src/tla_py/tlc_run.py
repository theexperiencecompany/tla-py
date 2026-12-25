"""Launch TLC: one worker for an exact breadth-first search, raced against several for a fast pass."""

import functools
import math
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

from tla_py.tlc_jar import find_jar
from tla_py.tlc_options import DEFAULT_TLC_SETTINGS, ModelTlcSettings
from tla_py.translate import MODULE_NAME

WORKERS_ENVIRONMENT_VARIABLE = "TLA_PY_WORKERS"
# TLC's parallel search scales poorly on these models: 4 workers 1.6x, 8 workers 1.8x one worker's speed.
MAX_WORKERS = 8
# A model one worker checks in this long never pays for starting a second JVM.
RACE_AFTER_SECONDS = 2.0
# TLC evaluates each nested call of the translated code as Java recursion on its worker's thread stack; at the
# JVM's default 1 MB, a chain of 16 library calls overflowed once the JIT had compiled the evaluator. The stack
# is reserved, not committed, so 64 MB costs nothing until a deep chain uses it (about 23 KB per call, interpreted).
TLC_THREAD_STACK = "-Xss64m"
# Modules are UTF-8 and so is what TLC prints, whatever the locale: a string past ASCII stays intact.
ENCODINGS = ("-Dfile.encoding=UTF-8", "-Dstdout.encoding=UTF-8", "-Dstderr.encoding=UTF-8")
JVM_OPTIONS = ("-XX:+UseParallelGC", TLC_THREAD_STACK, *ENCODINGS)
# Every search of a translation passes these, ahead of its workers, metadir and module.
SEARCH_OPTIONS = ("-nowarning", "-noGenerateSpecTE")
# The Java properties that name a runtime: another JDK, or another build of one, prints others.
JAVA_IDENTITY = ("java.home", "java.vm.vendor", "java.vm.version", "java.runtime.version")
# The file TLC wrote every distinct state it reached to, in the directory of the search's module.
REACHED_FILE = "reached.dump"
PASSED_LINE = "Model checking completed. No error has been found."
# Lines TLC prints as it moves from one phase to the next, in order.
PHASE_MARKERS = (
    ("startup", "TLC2 Version"),
    ("parse", "Starting..."),
    ("init", "Finished computing initial states"),
)


class TlcLaunchError(Exception):
    """TLC's process could not be started or read."""


def find_java() -> str:
    """The java on PATH, which TLC runs on."""
    java = shutil.which("java")
    if java is None:
        raise TlcLaunchError("java is not on PATH; TLC needs Java 11 or later")
    return java


@functools.cache
def java_identity(java: str) -> tuple[str, ...]:
    """The runtime java starts, read from its own properties: a launcher shim on PATH can switch JDKs."""
    shown = subprocess.run([java, "-XshowSettings:properties", "-version"], capture_output=True, text=True, check=False)
    if shown.returncode != 0:
        # macOS ships a /usr/bin/java stub that only prints "Unable to locate a Java Runtime".
        raise TlcLaunchError(
            f"{java} did not start; install Java 11 or later or set JAVA_HOME. It printed:\n{shown.stderr}"
        )
    properties = {}
    for line in shown.stderr.splitlines():
        name, separator, value = line.partition(" = ")
        if separator:
            properties[name.strip()] = value.strip()
    return tuple(f"{name}={properties.get(name, '')}" for name in JAVA_IDENTITY)


def tlc_command(java: str, *arguments: str, scratch: str | Path) -> list[str]:
    """Run TLC from the pinned jar with these arguments; it unpacks modules into scratch and never removes them."""
    return [java, *JVM_OPTIONS, f"-Djava.io.tmpdir={scratch}", "-cp", str(find_jar()), "tlc2.TLC", *arguments]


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


def search(
    java: str, directory: Path, settings: ModelTlcSettings = DEFAULT_TLC_SETTINGS
) -> tuple[str, dict[str, float]]:
    """Run TLC on directory's module; return its output and the seconds each phase took.

    One worker searches breadth-first, so its counterexample is a shortest one and its state count
    at a bound is exact. Several workers finish a passing search sooner but may find a longer trace
    first. Both run at once: a pass from the parallel run is the answer, anything else is the
    single worker's. The parallel run starts only once the single one has run RACE_AFTER_SECONDS.
    """
    with tempfile.TemporaryDirectory(prefix="tla-py-java-", ignore_cleanup_errors=True) as scratch:
        return _raced(functools.partial(_command, java, directory, Path(scratch)), directory, settings)


def _raced(
    command: Callable[[int], list[str]], directory: Path, settings: ModelTlcSettings
) -> tuple[str, dict[str, float]]:
    arguments = list(settings.arguments)
    if settings.is_single_run:
        # Only a simulation may spread over workers: a search's verdict must come from one breadth-first worker.
        workers = (settings.workers or 1) if settings.is_simulation else 1
        return _Run(command(workers) + arguments).wait()
    workers = settings.workers or search_workers()
    single = _Run(command(1) + _dump(directory, 1) + arguments)
    finished: queue.Queue[_Run] = queue.Queue()
    single.notify(finished)
    if workers == 1 or _exits_within(finished, RACE_AFTER_SECONDS):
        return _answer(single, directory, 1)
    parallel = _Run(command(workers) + _dump(directory, workers) + arguments)
    parallel.notify(finished)
    first = finished.get()
    if first is parallel and PASSED_LINE in parallel.output():
        single.kill()
        return _answer(parallel, directory, workers)
    parallel.kill()
    return _answer(single, directory, 1)


def _dump(directory: Path, workers: int) -> list[str]:
    """Have TLC write each distinct state to a file of this run's own: two runs race in one directory."""
    return ["-dump", str(directory / f"reached-{workers}.dump")]


def _answer(run: "_Run", directory: Path, workers: int) -> tuple[str, dict[str, float]]:
    """The output and phases of the run that decides, its states kept as REACHED_FILE."""
    answer = run.wait()
    dumped = directory / f"reached-{workers}.dump"
    if dumped.is_file():
        dumped.replace(directory / REACHED_FILE)
    return answer


def _exits_within(finished: "queue.Queue[_Run]", seconds: float) -> bool:
    try:
        finished.get(timeout=seconds)
    except queue.Empty:
        return False
    return True


def _command(java: str, directory: Path, scratch: Path, workers: int) -> list[str]:
    return tlc_command(
        java,
        *SEARCH_OPTIONS,
        "-workers",
        str(workers),
        "-metadir",
        str(directory / f"states-{workers}"),
        str(directory / f"{MODULE_NAME}.tla"),
        scratch=scratch,
    )


class _Run:
    """One TLC process, its output read by a thread that stamps each phase marker."""

    def __init__(self, command: list[str]) -> None:
        self.started = time.monotonic()
        self.process = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8"
        )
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

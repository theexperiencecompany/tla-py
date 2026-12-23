"""Score one installed package: how much of its public code tla-py runs with nothing written for it.

Usage: python -m tests.reach.measure PACKAGE > PACKAGE.json   (tests/reach/run.sh runs many, sandboxed)
Each line of the output is the score so far; the last one counts.

A line counts when a call tla-py makes runs it and that call ends well: it returns, or a raise statement
ends it. A call ended by an error Python itself raised (a TypeError in the first line, say) counts nothing and
is reported as noise, so inputs no caller would pass lower the score instead of raising it.
"""

import ast
import asyncio
import collections
import contextlib
import hashlib
import importlib.metadata
import inspect
import io
import json
import os
import re
import signal
import sys
import time
import types
import warnings
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from tla_py.classes import class_models
from tla_py.guard import CALL_ERRORS, RefusedCallError, guarded, time_limit
from tla_py.model import Action, Model, load_model

CALLS = 24
STATES = 4
LOAD_SECONDS = 20.0
CALL_SECONDS = 0.5
SOURCES = ("how the code uses it", "the checks and hints of the code it reaches", "its default", "its documentation")
CUT_SHORT = "the file crashed or hung the run"
TOOL = sys.monitoring.COVERAGE_ID
NOT_PUBLIC = re.compile(
    r"(^|/)(tests?|testing|_vendor|vendor|vendored|examples|benchmarks|conftest|__main__|setup)(/|\.py$|$)"
)
Definition = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass
class Score:
    """What one package gave: its public code, what ran, and how each call ended."""

    counts: collections.Counter[str] = field(default_factory=collections.Counter)
    # Lines that never ran, by why tla-py made no call that ran them.
    lost: collections.Counter[str] = field(default_factory=collections.Counter)


class Lines:
    """Which lines of which files run while a call is watched."""

    def __init__(self) -> None:
        self.running: set[tuple[str, int]] = set()
        self.ran: set[tuple[str, int]] = set()
        sys.monitoring.use_tool_id(TOOL, "tla-py reach")
        sys.monitoring.register_callback(TOOL, sys.monitoring.events.LINE, self._line)

    def _line(self, code: types.CodeType, line: int) -> object:
        self.running.add((code.co_filename, line))
        return sys.monitoring.DISABLE

    @contextlib.contextmanager
    def watched(self) -> Iterator[None]:
        self.running.clear()
        sys.monitoring.restart_events()
        sys.monitoring.set_events(TOOL, sys.monitoring.events.LINE)
        try:
            yield
        finally:
            sys.monitoring.set_events(TOOL, 0)

    def keep(self) -> None:
        self.ran |= self.running


def public_code(source: str, path: str) -> dict[str, set[int]]:
    """The code lines of each public function and method a file defines; one with no code of its own is left out."""
    tree = ast.parse(source)
    found: dict[str, set[int]] = {}
    for node in tree.body:
        if isinstance(node, Definition) and not node.name.startswith("_"):
            found |= _own_code(node, node.name)
        elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            for item in node.body:
                if isinstance(item, Definition) and not item.name.startswith("_"):
                    found |= _own_code(item, f"{node.name}.{item.name}")
    return found


def _own_code(node: Definition, name: str) -> dict[str, set[int]]:
    body = [item for item in node.body if not (isinstance(item, ast.Expr) and isinstance(item.value, ast.Constant))]
    is_stub = all(isinstance(item, ast.Pass) or _is_unimplemented(item) for item in body)
    if is_stub or any("overload" in ast.unparse(decorator) for decorator in node.decorator_list):
        return {}
    return {name: {part.lineno for item in body for part in ast.walk(item) if isinstance(part, ast.stmt)}}


def _is_unimplemented(node: ast.stmt) -> bool:
    return isinstance(node, ast.Raise) and node.exc is not None and "NotImplementedError" in ast.unparse(node.exc)


def spread(items: Sequence[object], count: int) -> list[object]:
    """At most count items, evenly over the whole list."""
    if len(items) <= count:
        return list(items)
    return [items[index * (len(items) - 1) // (count - 1)] for index in range(count)]


def call_all(model: Model, lines: Lines, score: Score) -> None:
    raising = _raise_lines()
    for action in model.actions:
        score.counts["called"] += 1
        # The weakest thing said about any of its parameters is what the call goes by.
        said = " ".join(model.notes.get(action.name, ()))
        source = next((source for source in SOURCES if f"going by {source}" in said), "its hints")
        for state in spread(model.initial_states, STATES):
            for arguments in spread(action.argument_lists, CALLS // STATES if len(model.initial_states) > 1 else CALLS):
                ending = _call(model, state, action, arguments, lines, raising)  # type: ignore[arg-type]
                score.counts[f"calls {ending}"] += 1
                score.counts[f"  {ending}, going by {source}"] += 1
                if ending in ("returned", "raised"):
                    lines.keep()
                elif ending == "refused":
                    break


def _call(
    model: Model,
    state: dict[str, object],
    action: Action,
    arguments: tuple[object, ...],
    lines: Lines,
    raising: Callable[[BaseException], bool],
) -> str:
    try:
        model.restore(state)
        with guarded({}), time_limit(seconds=CALL_SECONDS), lines.watched():
            result = action.call(arguments)
            if inspect.iscoroutine(result):
                asyncio.run(result)
    except RefusedCallError:
        return "refused"
    except CALL_ERRORS as error:
        return "raised" if raising(error) else "crashed"
    except BaseException:  # noqa: BLE001 - a stranger's code may raise anything
        return "refused"
    return "returned"


def _raise_lines() -> Callable[[BaseException], bool]:
    """Whether a raise statement, and not Python itself, raised an error."""
    known: dict[str, set[int]] = {}

    def is_raised(error: BaseException) -> bool:
        if isinstance(error, SystemExit):
            return True
        trace = error.__traceback__
        while trace is not None and trace.tb_next is not None:
            trace = trace.tb_next
        if trace is None:
            return False
        name = trace.tb_frame.f_code.co_filename
        if name not in known:
            try:
                tree = ast.parse(Path(name).read_text())
            except (OSError, SyntaxError, ValueError):
                known[name] = set()
            else:
                raises = [node for node in ast.walk(tree) if isinstance(node, ast.Raise)]
                known[name] = {line for node in raises for line in range(node.lineno, (node.end_lineno or 0) + 1)}
        return trace.tb_lineno in known[name]

    return is_raised


def why_shape(reason: str) -> str:
    """A reason without the names in it, so the same gap counts as one."""
    reason = re.sub(r"its parameter \S+", "its parameter X", reason)
    reason = re.sub(r"\b\w+(\.\w+)+: ", "", reason)
    return re.sub(r"[\d,]{2,}", "N", reason)[:110]


def measure(name: str, report: Callable[[Score], None], seconds: float) -> None:
    """Score a package's files in a fixed random order until the time is up: a big package is judged by a fair sample.

    A file counts from before it runs, so one that crashes or hangs the run is lost, not left out.
    """
    ends = time.monotonic() + seconds
    files = [file for file in importlib.metadata.files(name) or [] if str(file).endswith(".py")]
    public: dict[Path, dict[str, set[int]]] = {}
    for file in [file for file in files if not NOT_PUBLIC.search(str(file)) and ".." not in str(file)]:
        path = Path(str(file.locate())).resolve()
        with contextlib.suppress(OSError, SyntaxError, ValueError):
            if code := public_code(path.read_text(), str(path)):
                public[path] = code
    score, lines = Score(), Lines()
    order = sorted(public.items(), key=lambda item: hashlib.sha256(item[0].name.encode()).digest())
    for path, code in order:
        if time.monotonic() > ends:
            return
        size = sum(map(len, code.values()))
        score.counts["functions"] += len(code)
        score.counts["lines"] += size
        score.lost[CUT_SHORT] += size
        report(score)
        reasons = _run_file(path, lines, score)
        score.lost[CUT_SHORT] -= size
        for function, own in code.items():
            ran = {line for line in own if (str(path), line) in lines.ran}
            score.counts["functions run"] += bool(ran)
            score.counts["lines run"] += len(ran)
            if missed := len(own) - len(ran):
                why = reasons.get(function) or reasons.get(function.split(".")[0]) or reasons.get("")
                score.lost[why_shape(why) if why else "called, but no call that ended well got there"] += missed
        report(score)


def _run_file(path: Path, lines: Lines, score: Score) -> dict[str, str]:
    """Call everything tla-py can in one file; return why it left each other function, class or the file out."""
    try:
        with _deadline(LOAD_SECONDS):
            model = load_model(path)
            classes = class_models(model)
    except BaseException as error:  # noqa: BLE001 - as above
        return {"": f"the file doesn't load: {type(error).__name__}"}
    for item in (model, *classes.models):
        with contextlib.suppress(Exception):
            call_all(item, lines, score)
    reasons = {**dict(model.not_functions), **dict(model.skipped), **dict(classes.unchecked)}
    return reasons | {name: why for item in classes.models for name, why in item.skipped}


@contextlib.contextmanager
def _deadline(seconds: float) -> Iterator[None]:
    def stop(*_: object) -> None:
        raise TimeoutError

    signal.signal(signal.SIGALRM, stop)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)


def main() -> None:
    warnings.simplefilter("ignore")
    out = os.fdopen(os.dup(1), "w")
    # Some packages write to the descriptor itself, past sys.stdout.
    os.dup2(os.open(os.devnull, os.O_WRONLY), 1)

    def report(score: Score) -> None:
        out.write(json.dumps({"package": sys.argv[1], "counts": score.counts, "lost": score.lost}) + "\n")
        out.flush()

    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        measure(sys.argv[1], report, float(os.environ.get("REACH_SECONDS", "120")))
    # A stranger's threads and exit handlers must not hold the score up.
    os._exit(0)


if __name__ == "__main__":
    main()

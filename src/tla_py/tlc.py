"""Run the official TLC model checker on a translated model and read its verdict."""

import itertools
import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from tla_py.checker import INITIAL_LABEL, Outcome, Result, Step, is_user_throw
from tla_py.fingerprint import fingerprint
from tla_py.model import Model, State
from tla_py.translate import BOUND_INVARIANT, MODULE_NAME, Spec

JAR_ENVIRONMENT_VARIABLE = "TLA2TOOLS_JAR"
DEFAULT_JAR = Path(__file__).resolve().parents[2] / "vendor" / "tla2tools.jar"

STATE_HEADER = re.compile(r"^State (\d+): <(.*)>$")
COUNTS = re.compile(r"^([\d,]+) states generated, ([\d,]+) distinct states found, ([\d,]+) states left on queue\.$")
DEPTH = re.compile(r"^The depth of the complete state graph search is (\d+)\.$")
INVARIANT = re.compile(r"^Error: Invariant (\S+) is violated")
ASSERT_MESSAGE = re.compile(r'^"(tla-py-(?:exception|gap)): (.*)"$')


class TlcError(Exception):
    """TLC failed in a way that is a tla-py bug or setup problem, not a finding."""


class TranslationGapError(Exception):
    """The model reached Python behavior the translation doesn't cover."""


@dataclass(frozen=True)
class TlcRun:
    result: Result
    output: str


def find_jar() -> Path:
    """Return tla2tools.jar from TLA2TOOLS_JAR or the repo's vendor folder."""
    configured = os.environ.get(JAR_ENVIRONMENT_VARIABLE)
    jar = Path(configured) if configured else DEFAULT_JAR
    if not jar.is_file():
        raise TlcError(f"tla2tools.jar not found at {jar}. Run scripts/fetch-tlc.sh or set {JAR_ENVIRONMENT_VARIABLE}")
    return jar


def run_tlc(model: Model, spec: Spec, *, is_strict_throws: bool, workdir: Path | None = None) -> TlcRun:
    """Write the spec next to PyRuntime.tla, run TLC on it and parse the result."""
    directory = workdir or Path(tempfile.mkdtemp(prefix="tla-py-"))
    directory.mkdir(parents=True, exist_ok=True)
    runtime = resources.files("tla_py").joinpath("runtime/PyRuntime.tla")
    (directory / "PyRuntime.tla").write_text(runtime.read_text())
    (directory / f"{MODULE_NAME}.tla").write_text(spec.module)
    (directory / f"{MODULE_NAME}.cfg").write_text(spec.config)
    java = shutil.which("java")
    if java is None:
        raise TlcError("java is not on PATH; TLC needs Java 11 or later")
    completed = subprocess.run(
        [
            java,
            "-XX:+UseParallelGC",
            "-cp",
            str(find_jar()),
            "tlc2.TLC",
            "-nowarning",
            "-workers",
            "1",
            "-noGenerateSpecTE",
            "-metadir",
            str(directory / "states"),
            f"{MODULE_NAME}.tla",
        ],
        cwd=directory,
        capture_output=True,
        text=True,
        check=False,
    )
    output = completed.stdout + completed.stderr
    if "TLC2 Version" not in output:
        # macOS ships a /usr/bin/java stub that only prints "Unable to locate a Java Runtime".
        raise TlcError(f"{java} did not start TLC; install Java 11 or later or set JAVA_HOME. It printed:\n{output}")
    return TlcRun(_parse(model, output, is_strict_throws=is_strict_throws), output)


def _parse(model: Model, output: str, *, is_strict_throws: bool) -> Result:
    lines = output.splitlines()
    generated = distinct = queued = depth = 0
    for line in lines:
        if match := COUNTS.match(line):
            generated, distinct, queued = (int(group.replace(",", "")) for group in match.groups())
        if match := DEPTH.match(line):
            depth = int(match.group(1))
    states = _trace_states(model, lines)
    counts = {"generated": generated, "distinct": distinct, "queued": queued, "depth": depth}
    if any(line.startswith("Model checking completed. No error has been found.") for line in lines):
        return Result(Outcome.PASSED, **counts)
    for index, line in enumerate(lines):
        if match := INVARIANT.match(line):
            name = match.group(1)
            if name == BOUND_INVARIANT:
                return Result(Outcome.BOUND, "Stopped at the state bound; the search is incomplete.", **counts)
            prop = name.removeprefix("Inv_")
            _confirm_invariant_fails(model, prop, states[-1])
            return Result(Outcome.INVARIANT, f"Invariant {prop} is violated.", _label_trace(model, states), **counts)
        if "The first argument of Assert evaluated to FALSE" in line:
            message = ASSERT_MESSAGE.match(lines[index + 1]) if index + 1 < len(lines) else None
            if message is None:
                raise TlcError("TLC reported a failed Assert tla-py didn't write:\n" + output)
            kind, text = message.groups()
            text = text.replace('\\"', '"')
            if kind == "tla-py-gap":
                raise TranslationGapError(text)
            where, _bar, error = text.partition("|")
            if where:
                # A check that raises while TLC computes initial states comes with no state printed.
                if not states:
                    states = [_failing_initial_state(model, where, error.split(":")[0], is_strict_throws)]
                trace = _label_trace(model, states)
                return Result(Outcome.EXCEPTION, f"Check {where} raised {error}", trace, **counts)
            failing = _find_failing_call(model, states[-1], error.split(":")[0], is_strict_throws=is_strict_throws)
            return Result(Outcome.EXCEPTION, error, [*_label_trace(model, states), Step(failing, {})], **counts)
        if line.startswith("Error: Deadlock reached."):
            return Result(Outcome.DEADLOCK, "Deadlock reached.", _label_trace(model, states), **counts)
    raise TlcError("TLC ended without a verdict tla-py knows:\n" + output)


def _trace_states(model: Model, lines: list[str]) -> list[State]:
    """Read every state TLC printed after "The behavior up to this point is"."""
    states: list[State] = []
    block: list[str] | None = None
    for line in [*lines, ""]:
        is_initial_violation = line.startswith("Error: Invariant") and "violated by the initial state" in line
        if STATE_HEADER.match(line) or is_initial_violation:
            block = []
        elif block is not None and line.strip():
            block.append(line)
        elif block is not None:
            states.append(_read_state(model, " ".join(block)))
            block = None
    return states


def _read_state(model: Model, text: str) -> State:
    tokens = _tokenize(text)
    values: dict[str, object] = {}
    position = 0
    while position < len(tokens):
        if tokens[position] == "/\\":
            position += 1
        name, equals = tokens[position], tokens[position + 1]
        if equals != "=":
            raise TlcError(f"can't read TLC's state: {text}")
        value, position = _parse_value(tokens, position + 2)
        values[name] = value
    if not model.state_names:
        return {}
    return {name: decode(values[f"g_{name}"]) for name in model.state_names}


TOKEN = re.compile(
    r'\s*(?:(?P<string>"(?:[^"\\]|\\.)*")|(?P<number>-?\d+)|(?P<word>[A-Za-z_]\w*)|(?P<punct><<|>>|\|->|/\\|[\[\]{},=]))'
)


def _tokenize(text: str) -> list[str]:
    tokens = []
    position = 0
    text = text.rstrip()
    while position < len(text):
        match = TOKEN.match(text, position)
        if match is None:
            raise TlcError(f"can't read TLC's value at: {text[position : position + 60]}")
        tokens.append(match.group(match.lastgroup or ""))
        position = match.end()
    return tokens


def _parse_value(tokens: list[str], position: int) -> tuple[object, int]:
    lexeme = tokens[position]
    if lexeme.startswith('"'):
        return json.loads(lexeme), position + 1
    if lexeme.lstrip("-").isdigit():
        return int(lexeme), position + 1
    if lexeme in ("TRUE", "FALSE"):
        return lexeme == "TRUE", position + 1
    closers = {"<<": ">>", "{": "}", "[": "]"}
    if lexeme not in closers:
        raise TlcError(f"can't read TLC's value starting with {lexeme}")
    closer = closers[lexeme]
    position += 1
    record: dict[str, object] = {}
    items: list[object] = []
    while tokens[position] != closer:
        if lexeme == "[":
            field_name = tokens[position]
            item, position = _parse_value(tokens, position + 2)
            record[field_name] = item
        else:
            item, position = _parse_value(tokens, position)
            items.append(item)
        if tokens[position] == ",":
            position += 1
    return (record if lexeme == "[" else items), position + 1


def decode(value: object) -> object:
    """Turn a tagged PyRuntime value from TLC's JSON back into a Python value."""
    if not isinstance(value, dict) or "t" not in value:
        raise TlcError(f"TLC returned a value tla-py didn't encode: {value!r}")
    kind = value["t"]
    items = value.get("v")
    if kind in ("int", "bool", "str"):
        return items
    if kind == "none":
        return None
    if kind == "list":
        return [decode(item) for item in items]
    if kind == "tuple":
        return tuple(decode(item) for item in items)
    if kind == "dict":
        return {decode(key): decode(item) for key, item in zip(value["k"], items, strict=True)}
    if kind == "set":
        return {decode(item) for item in items}
    if kind == "frozenset":
        return frozenset(decode(item) for item in items)
    raise TlcError(f"TLC returned a {kind} value, which can't be state")


def _label_trace(model: Model, states: list[State]) -> list[Step]:
    """Name the call behind each step by replaying it on the real module."""
    if not states:
        return []
    steps = [Step(INITIAL_LABEL, states[0])]
    for before, after in itertools.pairwise(states):
        steps.append(Step(_find_call(model, before, after), after))
    return steps


def _find_call(model: Model, before: State, after: State) -> str:
    target = fingerprint(after)
    for action in model.actions:
        for arguments in action.argument_lists:
            model.restore(before)
            try:
                action.call(arguments)
            except Exception:
                continue
            if fingerprint(model.snapshot()) == target:
                return action.label(arguments)
    raise TlcError("TLC reported a step no Python call makes; the translation disagrees with Python")


def _confirm_invariant_fails(model: Model, name: str, state: State) -> None:
    """Replay TLC's counterexample: the invariant must return False on that state in Python too."""
    prop = next(prop for prop in model.properties if prop.name == name)
    model.restore(state)
    if prop.function() is not False:
        raise TlcError(f"TLC says {name} fails on a state where Python's {name} holds; the translation disagrees")


def _failing_initial_state(model: Model, check_name: str, error_class: str, is_strict_throws: bool) -> State:
    prop = next(prop for prop in model.properties if prop.name == check_name)
    for state in model.initial_states:
        model.restore(state)
        try:
            prop.function()
        except Exception as error:
            if type(error).__name__ == error_class and (is_strict_throws or not is_user_throw(error, model)):
                return state
    raise TlcError(f"TLC says {check_name} raised in an initial state, but it raises in none in Python")


def _find_failing_call(model: Model, state: State, error_class: str, *, is_strict_throws: bool) -> str:
    """Replay TLC's counterexample: find the call that raises TLC's error class in Python."""
    for action in model.actions:
        for arguments in action.argument_lists:
            model.restore(state)
            try:
                action.call(arguments)
            except Exception as error:
                if type(error).__name__ == error_class and (is_strict_throws or not is_user_throw(error, model)):
                    return action.label(arguments)
    raise TlcError(f"TLC reported a {error_class} that no Python call raises there; the translation disagrees")

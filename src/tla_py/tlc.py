"""Run the official TLC model checker on a translated model and read its verdict."""

import contextlib
import dataclasses
import datetime
import itertools
import re
import tempfile
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from tla_py import manyan_run, tlc_cache
from tla_py.fingerprint import fingerprint
from tla_py.liveness import Tracker
from tla_py.loop import CheckedLoop
from tla_py.model import Model, State
from tla_py.objects import HEAP_FIELD, Decoder
from tla_py.schedule import Call, Resume, Start, Transition
from tla_py.tasks import Applied, Failed, LockState, Run, key_of, task_label
from tla_py.tla_values import TlaValueError, read_state
from tla_py.tlc_options import DEFAULT_TLC_SETTINGS, ModelTlcSettings
from tla_py.tlc_run import JVM_OPTIONS, PASSED_LINE, REACHED_FILE, SEARCH_OPTIONS, TlcLaunchError, find_java, search
from tla_py.translate import BOUND_INVARIANT, LAST, STATE, Spec
from tla_py.value_classes import load_class
from tla_py.verdict import INITIAL_LABEL, Lasso, Outcome, Result, Step, is_user_throw

STATE_HEADER = re.compile(r"^State (\d+): <(.*)>$")
COUNTS = re.compile(r"^([\d,]+) states generated, ([\d,]+) distinct states found, ([\d,]+) states left on queue\.$")
DEPTH = re.compile(r"^The depth of the complete state graph search is (\d+)\.$")
SIMULATED = re.compile(r"^The number of states generated: ([\d,]+)$")
INVARIANT = re.compile(r"^Error: Invariant (\S+) is violated")
STEP_RULE = re.compile(r"^Error: Action property Prop_(\w+) is violated\.$")
TEMPORAL = re.compile(r"^Error: Temporal propert(?:y|ies)(.*) (?:was|were) violated\.$")
BACK_TO = re.compile(r"^Back to state (\d+): ")
STUTTERING = re.compile(r"^State \d+: Stuttering$")
DUMPED_HEADER = re.compile(r"^State \d+:$")
# The cross-check compares the contents of at most this many states: past it, reading them costs more than TLC.
MAX_COMPARED_STATES = 10_000
ASSERT_MESSAGE = re.compile(r'^"(tla-py-(?:exception|gap)): (.*)"$')


class TlcError(Exception):
    """TLC failed in a way that is a tla-py bug or setup problem, not a finding."""


class TranslationGapError(Exception):
    """The model reached Python behavior the translation doesn't cover."""


@dataclass(frozen=True)
class TlcRun:
    result: Result
    output: str
    # Seconds TLC spent in each phase: startup (JVM), parse, init, search; empty when TLC's output was cached.
    phases: dict[str, float] = field(default_factory=dict)


def run_tlc(
    model: Model,
    spec: Spec,
    *,
    is_strict_throws: bool,
    workdir: Path | None = None,
    max_tasks: int = 2,
    settings: ModelTlcSettings = DEFAULT_TLC_SETTINGS,
    checker: str = "tlc",
) -> TlcRun:
    """Write the spec next to the runtime modules it extends, run TLC (or, with checker "manyan", Manyan) on it
    and parse the result.

    A search TLC already ran on the same files with the same options is read from tlc_cache instead. The files stay
    only in a workdir that was asked for.
    """
    files = {f"{name}.tla": text for name, text in spec.modules.items()}
    files[f"{spec.name}.tla"] = spec.module
    files[f"{spec.name}.cfg"] = spec.config
    if spec.has_liveness:
        # Temporal properties are checked once, on the whole state graph, as the Python search checks them.
        settings = dataclasses.replace(settings, arguments=(*settings.arguments, "-lncheck", "final"))
    run = _run_manyan if checker == "manyan" else _run_java
    asked = None if workdir is None else contextlib.nullcontext(str(workdir))
    with asked or tempfile.TemporaryDirectory(prefix="tla-py-", ignore_cleanup_errors=True) as folder:
        directory = Path(folder)
        directory.mkdir(parents=True, exist_ok=True)
        for name, text in files.items():
            (directory / name).write_text(text, encoding="utf-8")
        output, dumped, phases, fresh_key = run(files, directory, settings)
    result = _parse(
        model,
        output,
        is_strict_throws=is_strict_throws,
        max_tasks=max_tasks,
        is_simulation=settings.is_simulation,
        decoder=spec.decoder,
    )
    if result.outcome is Outcome.PASSED and dumped:
        result.states = _reached(model, dumped, spec.decoder)
    if fresh_key:
        tlc_cache.store(fresh_key, output, dumped)
    return TlcRun(result, output, phases)


def _run_java(
    files: dict[str, str], directory: Path, settings: ModelTlcSettings
) -> tuple[str, str, dict[str, float], str | None]:
    run_key = None
    try:
        java = find_java()
        # A simulation samples at random, and a single run's options write files TLC must write again.
        if tlc_cache.is_enabled() and not settings.is_single_run:
            run_key = tlc_cache.key(java, files, (*JVM_OPTIONS, *SEARCH_OPTIONS, *settings.arguments))
    except TlcLaunchError as error:
        raise TlcError(str(error)) from error
    cached = tlc_cache.load(run_key) if run_key else None
    if cached is not None:
        output, dumped, phases = *cached, {}
    else:
        output, phases = search(java, directory, settings)
        dumped = _dumped(directory / REACHED_FILE)
    if "TLC2 Version" not in output:
        # macOS ships a /usr/bin/java stub that only prints "Unable to locate a Java Runtime".
        raise TlcError(f"{java} did not start TLC; install Java 11 or later or set JAVA_HOME. It printed:\n{output}")
    return output, dumped, phases, run_key if cached is None else None


def _run_manyan(
    files: dict[str, str], directory: Path, settings: ModelTlcSettings
) -> tuple[str, str, dict[str, float], str | None]:
    """Manyan's output for the module, from tlc_cache when this Manyan already checked these files."""
    for name, text in files.items():
        (directory / name).write_text(text, encoding="utf-8")
    run_key = None
    try:
        manyan = manyan_run.find_manyan()
        if tlc_cache.is_enabled():
            run_key = tlc_cache.key_for_manyan(manyan, files, (f"workers={settings.workers or 1}",))
    except manyan_run.ManyanLaunchError as error:
        raise TlcError(str(error)) from error
    cached = tlc_cache.load(run_key) if run_key else None
    try:
        if cached is not None:
            output, dumped, phases = *cached, {}
        else:
            output, phases = manyan_run.search(manyan, directory, settings)
            dumped = _dumped(directory / REACHED_FILE)
    except manyan_run.ManyanLaunchError as error:
        raise TlcError(str(error)) from error
    if manyan_run.VERSION_LINE not in output:
        raise TlcError(f"{manyan} did not start Manyan. It printed:\n{output}")
    return output, dumped, phases, run_key if cached is None else None


def _dumped(path: Path) -> str:
    """The first MAX_COMPARED_STATES states TLC dumped, as it wrote them; empty when it dumped none."""
    if not path.is_file():
        return ""
    kept: list[str] = []
    count = 0
    is_crlf = False
    with path.open(encoding="utf-8", newline="\n") as lines:
        for line in lines:
            if line.endswith("\r\n") and DUMPED_HEADER.match(line.rstrip("\r\n")):
                # TLC ends lines the way its platform does; a header holds none of the model's own text.
                is_crlf = True
            text = line.replace("\r\n", "\n") if is_crlf else line
            count += DUMPED_HEADER.match(text) is not None
            if count > MAX_COMPARED_STATES:
                break
            kept.append(text)
    path.unlink()
    return "".join(kept)


def _reached(model: Model, dumped: str, decoder: Decoder | None) -> Iterator[State]:
    """The module state in each state TLC dumped, read when the cross-check asks for it."""
    block: list[str] = []
    for line in [*dumped.split("\n"), "State 0:"]:
        if DUMPED_HEADER.match(line):
            if block:
                yield _read_state(model, " ".join(block), decoder)[0]
            block = []
        elif line.strip():
            block.append(line)


def _parse(
    model: Model,
    output: str,
    *,
    is_strict_throws: bool,
    max_tasks: int,
    is_simulation: bool,
    decoder: Decoder | None = None,
) -> Result:
    # Only a newline ends a line: a string TLC prints may hold other line breaks (\x0b, \x1c) raw.
    lines = output.split("\n")
    generated = distinct = queued = depth = 0
    for line in lines:
        if match := COUNTS.match(line):
            generated, distinct, queued = (int(group.replace(",", "")) for group in match.groups())
        if match := DEPTH.match(line):
            depth = int(match.group(1))
        if is_simulation and (match := SIMULATED.match(line)):
            generated = int(match.group(1).replace(",", ""))
    counts = {"generated": generated, "distinct": distinct, "queued": queued, "depth": depth}
    if any(line.startswith(PASSED_LINE) for line in lines):
        return Result(Outcome.PASSED, **counts)
    if is_simulation and not any(line.startswith("Error:") for line in lines) and generated:
        return Result(Outcome.PASSED, **counts)
    entries = _trace_states(model, lines, decoder)
    if model.is_async:
        reader: _SyncTrace | _AsyncTrace = _AsyncTrace(model, entries, max_tasks, is_strict_throws)
    else:
        reader = _SyncTrace(model, [state for state, _last in entries], is_strict_throws)
    try:
        return _verdict(output, lines, reader, counts)
    finally:
        reader.close()


def _verdict(output: str, lines: list[str], reader: "_SyncTrace | _AsyncTrace", counts: dict[str, int]) -> Result:
    for index, line in enumerate(lines):
        if match := STEP_RULE.match(line):
            name = match.group(1)
            message = reader.confirm_step_rule_fails(name)
            return Result(Outcome.STEP_RULE, message, reader.steps(), **counts, property_name=name)
        if match := TEMPORAL.match(line):
            # TLC names each property the lasso violates ("A, B, and C"); the first is the one reported.
            names = re.findall(r"Prop_(\w+)", match.group(1))
            if not names:
                raise TlcError("TLC reported a temporal property violation without naming it:\n" + output)
            name = names[0]
            steps, lasso = reader.lasso(_back_to(lines[index:]))
            message = f"Temporal property {name} was violated."
            return Result(Outcome.TEMPORAL, message, steps, **counts, lasso=lasso, property_name=name)
        if match := INVARIANT.match(line):
            name = match.group(1)
            if name == BOUND_INVARIANT:
                return Result(Outcome.BOUND, "Stopped at the state bound; the search is incomplete.", **counts)
            prop = name.removeprefix("Inv_")
            reader.confirm_invariant_fails(prop)
            return Result(Outcome.INVARIANT, f"Invariant {prop} is violated.", reader.steps(), **counts)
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
                trace = reader.check_raises(where, error.split(":")[0])
                return Result(Outcome.EXCEPTION, f"Check {where} raised {error}", trace, **counts)
            failing = reader.failing_call(error.split(":")[0])
            return Result(Outcome.EXCEPTION, error, [*reader.steps(), Step(failing, {})], **counts)
        if line.startswith("Error: Deadlock reached."):
            return Result(Outcome.DEADLOCK, "Deadlock reached.", reader.steps(), **counts)
    raise TlcError("TLC ended without a verdict tla-py knows:\n" + output)


def _back_to(lines: list[str]) -> int | None:
    """Where a liveness counterexample loops back to, from TLC's last line about it; None when it stutters.

    A violation TLC finds while it builds the graph (a property it can refute on a finite prefix)
    is printed with no marker; TLC reads it as the last state stuttering forever, and so does this.
    """
    for line in lines:
        if match := BACK_TO.match(line):
            return int(match.group(1))
        if STUTTERING.match(line):
            return None
    return None


def _trace_states(
    model: Model, lines: list[str], decoder: Decoder | None = None
) -> list[tuple[State, Mapping[str, object] | None]]:
    """Read every state TLC printed after "The behavior up to this point is", with the call that led to it."""
    states: list[tuple[State, Mapping[str, object] | None]] = []
    block: list[str] | None = None
    for line in [*lines, ""]:
        is_initial_violation = line.startswith("Error: Invariant") and "violated by the initial state" in line
        if STATE_HEADER.match(line) or is_initial_violation:
            block = []
        elif block is not None and line.strip():
            block.append(line)
        elif block is not None:
            states.append(_read_state(model, " ".join(block), decoder))
            block = None
    return states


def _read_state(model: Model, text: str, decoder: Decoder | None = None) -> tuple[State, Mapping[str, object] | None]:
    try:
        values = read_state(text)
    except TlaValueError as error:
        raise TlcError(str(error)) from error
    last = values.get(LAST)
    if last is not None and not isinstance(last, Mapping):
        raise TlcError(f"can't read TLC's {LAST}: {last!r}")
    state = values.get(STATE)
    if not isinstance(state, Mapping):
        raise TlcError(f"can't read TLC's {STATE}: {state!r}")
    resolve = state_resolver(state, decoder)
    if last is not None and isinstance(last.get("args"), tuple | list):
        # Decoded here, with the state's resolver, so an Enum or object argument reads like the state does.
        last = {**last, "args": tuple(decode(argument, resolve) for argument in last["args"])}  # type: ignore[union-attr]
    return {name: decode(state[f"g_{name}"], resolve) for name in model.state_names}, last


def state_resolver(
    state: Mapping[str, object], decoder: Decoder | None
) -> Callable[[Mapping[str, object]], object] | None:
    """How to rebuild the objects and shared containers a TLC state's values refer to, from its heap."""
    if decoder is None:
        return None
    heap = state.get(HEAP_FIELD, ())
    return decoder.resolver(list(heap) if isinstance(heap, tuple | list) else [], decode)


def decode(value: object, resolve: Callable[[Mapping[str, object]], object] | None = None) -> object:
    """Turn a tagged PyRuntime value from TLC's JSON back into a Python value; resolve rebuilds objects."""
    if not isinstance(value, Mapping) or "t" not in value:
        raise TlcError(f"TLC returned a value tla-py didn't encode: {value!r}")
    kind = value["t"]
    items = value.get("v")
    if kind in ("int", "str") and "en" in value and resolve is not None:
        return resolve(value)
    if kind in ("int", "bool", "str"):
        return items
    if kind == "bytes":
        return items.encode("ascii")  # type: ignore[union-attr]
    if kind == "none":
        return None
    if kind == "list":
        return [decode(item, resolve) for item in items]
    if kind == "tuple":
        decoded = tuple(decode(item, resolve) for item in items)
        return load_class(value["cls"])(*decoded) if "cls" in value else decoded  # type: ignore[arg-type]
    if kind == "dict":
        pairs = {decode(key, resolve): decode(item, resolve) for key, item in zip(value["k"], items, strict=True)}
        if "cls" not in value:
            return pairs
        made = dict.__new__(load_class(value["cls"]))  # type: ignore[arg-type]
        dict.update(made, pairs)
        return made
    if kind == "set":
        return {decode(item, resolve) for item in items}
    if kind == "frozenset":
        return frozenset(decode(item, resolve) for item in items)
    if kind in ("ref", "cref", "enum") and resolve is not None:
        return resolve(value)
    if kind == "float":
        return value["n"] / 2 ** value["k"]
    if kind == "timedelta":
        return datetime.timedelta(days=value["d"], seconds=value["s"], microseconds=value["us"])
    if kind == "datetime":
        moment = datetime.datetime.fromordinal(value["o"]) + datetime.timedelta(
            seconds=value["s"], microseconds=value["us"]
        )
        return moment.replace(tzinfo=datetime.UTC) if value["tz"] == "utc" else moment
    if kind == "tz":
        return datetime.UTC
    if kind == "lock":
        waiters = value["waiters"]
        if not isinstance(waiters, tuple):
            raise TlcError(f"TLC returned a lock tla-py didn't encode: {value!r}")
        return LockState(bool(value["locked"]), tuple(int(slot) for slot in waiters), bool(value["woken"]))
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
    checked = [*model.properties, *model.declarations.predicates]
    prop = next(prop for prop in checked if prop.name == check_name)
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


class _SyncTrace:
    """A TLC trace of a sync model: each step is found by calling every action on the real module."""

    def __init__(self, model: Model, states: list[State], is_strict_throws: bool) -> None:
        self.model = model
        self.states = states
        self.is_strict_throws = is_strict_throws

    def steps(self) -> list[Step]:
        return _label_trace(self.model, self.states)

    def confirm_invariant_fails(self, name: str) -> None:
        _confirm_invariant_fails(self.model, name, self.states[-1])

    def check_raises(self, name: str, error_class: str) -> list[Step]:
        # A check that raises while TLC computes initial states comes with no state printed.
        if not self.states:
            self.states = [_failing_initial_state(self.model, name, error_class, self.is_strict_throws)]
        return self.steps()

    def failing_call(self, error_class: str) -> str:
        return _find_failing_call(self.model, self.states[-1], error_class, is_strict_throws=self.is_strict_throws)

    def confirm_step_rule_fails(self, name: str) -> str:
        """Replay TLC's last step: the always property must break on it in Python too; return Python's message."""
        if len(self.states) < 2:
            raise TlcError(f"TLC says {name} breaks on a trace without a step")
        after = self.states[-1]
        self.model.restore(after)
        key = fingerprint(self.model.snapshot())
        message = Tracker(self.model).step_rule_broken(
            name, self.states[-2], lambda: fingerprint(self.model.snapshot()), key
        )
        if message is None:
            raise TlcError(f"TLC says a step breaks {name}, but it holds there in Python; the translation disagrees")
        return message

    def lasso(self, back_to: int | None) -> tuple[list[Step], Lasso]:
        """Label TLC's lasso, finding the call that closes its loop by replaying it."""
        closing = "" if back_to is None else _find_call(self.model, self.states[-1], self.states[back_to - 1])
        keys = tuple(fingerprint(state) for state in self.states)
        return self.steps(), Lasso(back_to, closing, keys)

    def close(self) -> None:
        """Nothing stays live between calls of a sync model."""


class _AsyncTrace:
    """A TLC trace of an async model: replay its calls on real coroutines and compare every state."""

    def __init__(
        self,
        model: Model,
        entries: list[tuple[State, Mapping[str, object] | None]],
        max_tasks: int,
        is_strict_throws: bool,
    ) -> None:
        self.model = model
        self.max_tasks = max_tasks
        self.is_strict_throws = is_strict_throws
        self.loop = CheckedLoop()
        self.labelled: list[Step] = []
        self.transitions: list[Transition] = []
        self.keys: list[object] = []
        self.initial = 0
        self.run: Run | None = None
        if not entries:
            return
        first = key_of(entries[0][0], model)
        self.initial = next(
            (index for index, state in enumerate(model.initial_states) if key_of(state, model) == first), -1
        )
        if self.initial < 0:
            raise TlcError("TLC's trace starts in a state Python's module doesn't start in")
        self.run = Run.replay(model, self.loop, max_tasks, self.initial, ())
        self.labelled.append(Step(INITIAL_LABEL, entries[0][0]))
        self.keys.append(self.run.key())
        for position, (state, last) in enumerate(entries[1:], start=2):
            transition, label = self._transition(last)
            outcome = self.run.apply(transition, is_strict_throws=False)
            if outcome is not Applied.STEPPED or key_of(self.run.globals(), model) != key_of(state, model):
                raise TlcError(
                    f"TLC's state {position} ({label}) is not what Python reaches; the translation disagrees"
                )
            self.transitions.append(transition)
            self.labelled.append(Step(label, state))
            self.keys.append(self.run.key())

    def _transition(self, last: Mapping[str, object] | None) -> tuple[Transition, str]:
        if last is None:
            raise TlcError("TLC printed an async model's state without the call that led to it")
        action = next((action for action in self.model.actions if action.name == last["fn"]), None)
        if action is None:
            raise TlcError(f"TLC named a call to {last['fn']!r}, which is no action")
        arguments_raw = last["args"]
        if not isinstance(arguments_raw, tuple):
            raise TlcError(f"can't read TLC's call arguments: {arguments_raw!r}")
        arguments = tuple(arguments_raw)
        slot = int(last["slot"])  # type: ignore[call-overload]
        if last["act"] == "start":
            return Start(action, arguments), task_label(action.label(arguments), slot, is_resume=False)
        if last["act"] == "resume":
            return Resume(slot), task_label(action.label(arguments), slot, is_resume=True)
        return Call(action, arguments), action.label(arguments)

    def steps(self) -> list[Step]:
        return self.labelled

    def confirm_invariant_fails(self, name: str) -> None:
        prop = next(prop for prop in self.model.properties if prop.name == name)
        if self.run is None or prop.function() is not False:
            raise TlcError(f"TLC says {name} fails on a state where Python's {name} holds; the translation disagrees")

    def check_raises(self, name: str, error_class: str) -> list[Step]:
        if self.run is None:
            return [Step(INITIAL_LABEL, _failing_initial_state(self.model, name, error_class, self.is_strict_throws))]
        return self.labelled

    def failing_call(self, error_class: str) -> str:
        if self.run is None:
            raise TlcError("TLC reported a failing call with no state before it")
        for transition, label, _name in self.run.enabled():
            attempt = Run.replay(self.model, self.loop, self.max_tasks, self.initial, tuple(self.transitions))
            try:
                outcome = attempt.apply(transition, is_strict_throws=self.is_strict_throws)
                if isinstance(outcome, Failed) and type(outcome.error).__name__ == error_class:
                    return label
            finally:
                attempt.close()
        raise TlcError(f"TLC reported a {error_class} that no Python call raises there; the translation disagrees")

    def confirm_step_rule_fails(self, name: str) -> str:
        """The always property must break on TLC's last step in Python too; return Python's message."""
        if self.run is None or len(self.labelled) < 2:
            raise TlcError(f"TLC says {name} breaks on a trace without a step")
        message = Tracker(self.model).step_rule_broken(name, self.labelled[-2].state, self.run.key, self.keys[-1])
        if message is None:
            raise TlcError(f"TLC says a step breaks {name}, but it holds there in Python; the translation disagrees")
        return message

    def lasso(self, back_to: int | None) -> tuple[list[Step], Lasso]:
        """TLC's lasso as replayed: find the transition from the last state back to state back_to."""
        if back_to is None:
            return self.labelled, Lasso(None, "", tuple(self.keys))
        if self.run is None:
            raise TlcError("TLC printed a loop without a state")
        target = self.keys[back_to - 1]
        for transition, label, _name in self.run.enabled():
            attempt = Run.replay(self.model, self.loop, self.max_tasks, self.initial, tuple(self.transitions))
            try:
                outcome = attempt.apply(transition, is_strict_throws=False)
                if outcome is Applied.STEPPED and attempt.key() == target:
                    return self.labelled, Lasso(back_to, label + attempt.step_note(), tuple(self.keys))
            finally:
                attempt.close()
        raise TlcError(f"TLC loops back to state {back_to} by a step Python can't take; the translation disagrees")

    def close(self) -> None:
        if self.run is not None:
            self.run.close()
        self.loop.close()

"""Check a plain TLA+ spec with the official TLC: from the command line, or from Python with a typed result."""

import re
import subprocess
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from tla_py.objects import HEAP
from tla_py.tla_config import ModelConfig
from tla_py.tla_values import read_state
from tla_py.tlc import COUNTS, DEPTH, SIMULATED, decode, state_resolver
from tla_py.tlc_options import TlcOption
from tla_py.tlc_run import TlcLaunchError, find_java, tlc_command
from tla_py.translate import STATE, Spec

MODULE_HEADER = re.compile(r"^-{4,}\s*MODULE\s+(\w+)\s*-{4,}", re.MULTILINE)
STATE_HEADER = re.compile(r"^State (\d+): (?:<(.*)>|(Stuttering))$")
BACK_TO_STATE = re.compile(r"^Back to state (\d+)(?:: <(.*)>)?")
VIOLATED = (
    re.compile(r"^Error: Invariant (\S+) is violated"),
    re.compile(r"^Error: Action property (\S+) is violated"),
    re.compile(r"^Error: Temporal property (\S+) (?:was|is) violated"),
    re.compile(r"^Error: Assumption (.+) is false\."),
)
TRACE_STARTS = (
    "Error: The behavior up to this point is:",
    "Error: The following behavior constitutes a counter-example:",
)
INITIAL_LABEL = "Initial predicate"
PARSE_FAILED = 150
CONFIG_FAILED = 151


class CheckStatus(StrEnum):
    """TLC's verdict, named as TLA-ts names it."""

    SUCCESS = "success"
    ASSUMPTION_VIOLATION = "assumption-violation"
    INVARIANT_VIOLATION = "invariant-violation"
    PROPERTY_VIOLATION = "property-violation"
    LIVENESS_VIOLATION = "liveness-violation"
    DEADLOCK = "deadlock"
    ERROR = "error"


# TLC's exit codes; 12 is an invariant or an action property, told apart by the message.
EXIT_STATUSES = {
    0: CheckStatus.SUCCESS,
    10: CheckStatus.ASSUMPTION_VIOLATION,
    11: CheckStatus.DEADLOCK,
    12: CheckStatus.INVARIANT_VIOLATION,
    13: CheckStatus.LIVENESS_VIOLATION,
}


class SpecError(Exception):
    """TLC could not read the spec or its configuration; output holds what TLC printed."""

    def __init__(self, message: str, output: str) -> None:
        super().__init__(message)
        self.output = output


@dataclass(frozen=True)
class TraceStep:
    """One state of a trace: the action that led to it (None for an initial state) and each variable's value."""

    action: str | None
    label: str | None
    state: Mapping[str, object]


@dataclass(frozen=True)
class Violation:
    """The rule broken (None for a deadlock) and the states that break it.

    loop_start is the index in trace where a liveness counterexample's cycle starts, else None.
    """

    name: str | None
    trace: tuple[TraceStep, ...]
    loop_start: int | None = None


@dataclass(frozen=True)
class CheckResult:
    """What TLC found, with its counts, exit code and full output."""

    status: CheckStatus
    violation: Violation | None
    failure: str | None
    generated_states: int
    distinct_states: int
    queued_states: int
    depth: int
    exit_code: int
    output: str


def resolve_spec(argument: str) -> Path:
    """The .tla file a command-line argument names: Spec, Spec.tla and Spec.cfg all name Spec.tla."""
    path = Path(argument)
    if path.suffix in (".tla", ".cfg"):
        return path.with_suffix(".tla")
    return path.with_name(path.name + ".tla")


def config_shown(spec: Path, options: Sequence[TlcOption]) -> str:
    """The configuration TLC will read: -config's value, else the .cfg beside the spec."""
    given = [option.values[0] for option in options if option.name == "-config"]
    return given[-1] if given else spec.with_suffix(".cfg").name


def run_spec(spec: Path, options: Sequence[TlcOption]) -> int:
    """Check a spec as TLC would, printing TLC's own output; return TLC's exit code."""
    arguments = [argument for option in options for argument in option.arguments()]
    with tempfile.TemporaryDirectory(prefix="tla-py-java-", ignore_cleanup_errors=True) as scratch:
        command = tlc_command(find_java(), *arguments, str(spec), scratch=scratch)
        return subprocess.run(command, check=False).returncode


def check(
    source: "str | Path | Spec",
    config: "str | ModelConfig | None" = None,
    *,
    workers: int = 1,
    is_continued: bool = False,
    liveness_check: str | None = None,
    max_set_size: int | None = None,
    is_view_printed: bool = False,
    is_lazy_value_expanded: bool = True,
    fingerprint_polynomial: int | None = None,
    coverage: int | None = None,
    options: Sequence[str] = (),
    on_print: Callable[[str], None] | None = None,
) -> CheckResult:
    """Model check a TLA+ module with TLC and read its verdict.

    source is the module's text, a path to a .tla file (its folder resolves EXTENDS), or a Spec from
    compile. config is the configuration's text or a ModelConfig; a .tla path defaults to the .cfg
    beside it. options are any further TLC options, as on the command line. on_print gets each line.
    """
    arguments = ["-workers", str(workers), "-noGenerateSpecTE"]
    arguments += ["-continue"] if is_continued else []
    arguments += ["-lncheck", liveness_check] if liveness_check else []
    arguments += ["-maxSetSize", str(max_set_size)] if max_set_size is not None else []
    arguments += ["-view"] if is_view_printed else []
    arguments += [] if is_lazy_value_expanded else ["-terse"]
    arguments += ["-fp", str(fingerprint_polynomial)] if fingerprint_polynomial is not None else []
    arguments += ["-coverage", str(coverage)] if coverage is not None else []
    arguments += list(options)
    config_text = config.to_text() if isinstance(config, ModelConfig) else config
    with tempfile.TemporaryDirectory(prefix="tla-py-check-") as scratch:
        directory = Path(scratch)
        module = source.resolve() if isinstance(source, Path) else _write_module(directory, source, config_text)
        if config_text is not None:
            (directory / "given.cfg").write_text(config_text)
            arguments += ["-config", str(directory / "given.cfg")]
        elif isinstance(source, str):
            raise ValueError("check needs a configuration for a module given as text")
        arguments += ["-metadir", str(directory / "states"), str(module)]
        output, exit_code = _run(tlc_command(find_java(), *arguments, scratch=scratch), module.parent, on_print)
    if exit_code in (PARSE_FAILED, CONFIG_FAILED):
        what = "spec" if exit_code == PARSE_FAILED else "configuration"
        raise SpecError(f"TLC could not read the {what}:\n{output}", output)
    result = parse_tlc_output(output, exit_code)
    return _decoded(result, source) if isinstance(source, Spec) and source.state_names else result


def parse_tlc_output(output: str, exit_code: int) -> CheckResult:
    """Read TLC's printed output and exit code into a CheckResult."""
    # Only a newline ends a line: a string TLC prints may hold other line breaks (\x0b, \x1c) raw.
    lines = output.split("\n")
    generated = distinct = queued = depth = 0
    for line in lines:
        if match := COUNTS.match(line):
            generated, distinct, queued = (int(group.replace(",", "")) for group in match.groups())
        elif match := SIMULATED.match(line):
            generated = int(match.group(1).replace(",", ""))
        elif match := DEPTH.match(line):
            depth = int(match.group(1))
    status = EXIT_STATUSES.get(exit_code, CheckStatus.ERROR)
    if status is CheckStatus.INVARIANT_VIOLATION and any(VIOLATED[1].match(line) for line in lines):
        status = CheckStatus.PROPERTY_VIOLATION
    violation = None if status in (CheckStatus.SUCCESS, CheckStatus.ERROR) else _violation(lines, status)
    failure = _failure(lines) if status is CheckStatus.ERROR else None
    return CheckResult(status, violation, failure, generated, distinct, queued, depth, exit_code, output)


def _write_module(directory: Path, source: "str | Spec", config_text: str | None) -> Path:
    if isinstance(source, Spec):
        for name, text in source.modules.items():
            (directory / f"{name}.tla").write_text(text)
        module = directory / f"{source.name}.tla"
        module.write_text(source.module)
        if config_text is None:
            (directory / f"{source.name}.cfg").write_text(source.config)
        return module
    header = MODULE_HEADER.search(source)
    if header is None:
        raise ValueError("the source has no ---- MODULE Name ---- line")
    module = directory / f"{header.group(1)}.tla"
    module.write_text(source)
    return module


def _run(command: list[str], cwd: Path, on_print: Callable[[str], None] | None) -> tuple[str, int]:
    lines = []
    with subprocess.Popen(
        command, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8"
    ) as process:
        if process.stdout is None:
            raise TlcLaunchError("TLC started without an output pipe")
        for line in process.stdout:
            lines.append(line)
            if on_print is not None:
                on_print(line.rstrip("\n"))
    output = "".join(lines)
    if "TLC2 Version" not in output:
        raise TlcLaunchError(
            f"{command[0]} did not start TLC; install Java 11 or later or set JAVA_HOME. It printed:\n{output}"
        )
    return output, process.returncode


def _violation(lines: list[str], status: CheckStatus) -> Violation:
    name = None
    for line in lines:
        for pattern in VIOLATED:
            if (match := pattern.match(line)) and match.lastindex:
                name = match.group(1)
                break
        if name is not None:
            break
    trace, loop_start = _trace(lines)
    return Violation(None if status is CheckStatus.DEADLOCK else name, tuple(trace), loop_start)


def _trace(lines: list[str]) -> tuple[list[TraceStep], int | None]:
    """Read the states TLC printed after a violation; a cycle back to an earlier state sets loop_start."""
    steps: list[TraceStep] = []
    loop_start = None
    header: tuple[str | None, str | None] | None = None
    block: list[str] = []
    is_tracing = False
    for line in [*lines, ""]:
        if line.startswith(TRACE_STARTS) or ("violated by the initial state" in line):
            is_tracing = True
            if "violated by the initial state" in line:
                header = (None, INITIAL_LABEL)
            continue
        if not is_tracing:
            continue
        if (match := STATE_HEADER.match(line)) and match.group(3):
            # The behaviour stutters forever in the last state: the cycle is that one state.
            loop_start = len(steps) - 1
            is_tracing = False
        elif match := STATE_HEADER.match(line):
            label = match.group(2)
            header = (None if not steps else _action(label), label)
        elif match := BACK_TO_STATE.match(line):
            loop_start = int(match.group(1)) - 1
            is_tracing = False
        elif header is not None and line.strip():
            block.append(line)
        elif header is not None:
            state = read_state(" ".join(block)) if block else (dict(steps[-1].state) if steps else {})
            steps.append(TraceStep(header[0], header[1], state))
            header, block = None, []
    return steps, loop_start


def _action(label: str) -> str | None:
    match = re.match(r"\w+", label)
    return match.group(0) if match else label


def _failure(lines: list[str]) -> str:
    errors = [index for index, line in enumerate(lines) if line.startswith("Error:")]
    if not errors:
        return "\n".join(lines[-5:])
    first = errors[0]
    end = next((index for index in range(first + 1, len(lines)) if not lines[index].strip()), len(lines))
    return "\n".join(lines[first:end])


def _decoded(result: CheckResult, spec: Spec) -> CheckResult:
    """Show a translated Python model's trace as its own variables and calls, not the encoding."""
    if result.violation is None:
        return result
    steps = []
    for step in result.violation.trace:
        encoded = step.state.get(STATE)
        if not isinstance(encoded, Mapping):
            raise ValueError(f"the compiled spec's trace has no {STATE} variable: {step.state!r}")
        resolve = state_resolver(encoded, spec.decoder)
        state = {name: decode(encoded[f"g_{name}"], resolve) for name in spec.state_names if name != HEAP}
        action = step.action.removeprefix("Act_") if step.action else None
        steps.append(TraceStep(action, step.label, state))
    name = result.violation.name.removeprefix("Inv_") if result.violation.name else None
    violation = Violation(name, tuple(steps), result.violation.loop_start)
    return CheckResult(
        result.status,
        violation,
        result.failure,
        result.generated_states,
        result.distinct_states,
        result.queued_states,
        result.depth,
        result.exit_code,
        result.output,
    )

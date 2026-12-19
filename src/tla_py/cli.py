"""Command line: tla-py model.py."""

import argparse
import json
import shlex
import sys
import time
from pathlib import Path

from tla_py.checker import check, uses_real_code_features
from tla_py.crosscheck import find_differences
from tla_py.model import Model, load_model
from tla_py.realcode import EnvironmentDeclarationError
from tla_py.replay import ScheduleError, replay
from tla_py.tasks import ReplayDivergedError, SharedStateError, UnkeyableValueError, UnschedulableAwaitError
from tla_py.tlc import TlcError, TranslationGapError, run_tlc
from tla_py.tlc_jar import TlcJarError
from tla_py.translate import TranslationError, explain, translate
from tla_py.verdict import INITIAL_LABEL, Outcome, Result

EXIT_UNTRANSLATABLE = 3
EXIT_DISAGREEMENT = 4
EXIT_TLC_FAILED = 5

EXIT_CODES = {
    Outcome.PASSED: 0,
    Outcome.BOUND: 2,
    Outcome.DEADLOCK: 11,
    Outcome.INVARIANT: 12,
    Outcome.STEP_RULE: 12,
    Outcome.EXCEPTION: 12,
    Outcome.TEMPORAL: 13,
}


def main() -> None:
    parser = argparse.ArgumentParser(prog="tla-py", description="Model check a Python file.")
    parser.add_argument("files", type=Path, nargs="+", help="a model; --explain takes several")
    parser.add_argument("--strict-throws", action="store_true", help="fail on errors the model raises itself too")
    parser.add_argument("--check-deadlock", action="store_true", help="fail on a state where no action changes state")
    parser.add_argument("--max-states", type=int, default=1_000_000, help="stop after this many distinct states")
    parser.add_argument("--max-tasks", type=int, default=2, help="async calls in flight at once (default 2)")
    parser.add_argument(
        "--max-faults", type=int, default=1, help="injected I/O failures per behaviour (default 1; 0 turns faults off)"
    )
    parser.add_argument(
        "--max-clock-steps", type=int, default=1, help="times logical time may jump to the next expiry (default 1)"
    )
    parser.add_argument(
        "--replay", metavar="SCHEDULE", help="run one schedule a trace printed against the real code, then stop"
    )
    parser.add_argument(
        "--engine",
        choices=("tlc", "python"),
        default="tlc",
        help="tlc: translate to TLA+ and check with TLC (default); python: run the Python directly",
    )
    parser.add_argument(
        "--no-cross-check", action="store_true", help="with --engine tlc, skip checking TLC's verdict against Python"
    )
    parser.add_argument("--emit-tla", type=Path, help="write the TLA+ module, its config and TLC's output here")
    parser.add_argument(
        "--explain", action="store_true", help="print, as JSON, which functions tla-py can check and why not; no check"
    )
    options = parser.parse_args()

    if options.explain:
        for file in options.files:
            print(json.dumps({"file": str(file), **_explain_file(file.resolve())}), flush=True)
        return
    if len(options.files) != 1:
        parser.error("checking takes exactly one file; only --explain takes several")
    path = options.files[0].resolve()
    model = load_model(path)
    for name, reason in model.skipped:
        print(f"tla-py calls no {name}: {reason}")
    for name, reason in model.untracked:
        print(f"tla-py tracks no {name} as state: {reason}")
    print(
        f"Checking {path.name}: {len(model.state_names)} state variables, "
        f"{len(model.actions)} actions, {len(model.properties)} invariants and checks, "
        f"{len(model.initial_states)} initial states." + _declared(model)
    )
    started = time.monotonic()
    settings = {
        "is_strict_throws": options.strict_throws,
        "should_check_deadlock": options.check_deadlock,
        "max_states": options.max_states,
        "max_tasks": options.max_tasks,
    }
    real_code = {"max_faults": options.max_faults, "max_clock_steps": options.max_clock_steps}
    if options.replay is not None:
        _replay(model, options, real_code, started)
    if options.engine == "tlc" and uses_real_code_features(model):
        print(
            "This model declares an environment or max_calls, which TLC's translation doesn't cover: "
            "checking it by running the Python directly."
        )
        options.engine = "python"
    settings = {**settings, **real_code} if options.engine == "python" else settings
    if options.engine == "python":
        result = _check_directly(model, settings)
        _report(model, result, time.monotonic() - started)
        sys.exit(EXIT_CODES[result.outcome])
    try:
        spec = translate(model, **settings)
        run = run_tlc(
            model, spec, is_strict_throws=options.strict_throws, workdir=options.emit_tla, max_tasks=options.max_tasks
        )
    except (TranslationError, TranslationGapError) as error:
        print(f"tla-py can't check {path.name} with TLC: {error}")
        print("Run it with --engine python to check it by running the Python directly.")
        sys.exit(EXIT_UNTRANSLATABLE)
    except (TlcError, TlcJarError) as error:
        print(f"tla-py couldn't run TLC: {error}")
        sys.exit(EXIT_TLC_FAILED)
    if options.emit_tla:
        (options.emit_tla / "tlc-output.txt").write_text(run.output)
    if not options.no_cross_check:
        differences = find_differences(_check_directly(model, settings), run.result)
        if differences:
            print("tla-py bug: TLC's verdict on the TLA+ translation disagrees with running the Python:")
            for difference in differences:
                print(f"  {difference}")
            sys.exit(EXIT_DISAGREEMENT)
    _report(model, run.result, time.monotonic() - started)
    sys.exit(EXIT_CODES[run.result.outcome])


UNCHECKABLE = (
    SharedStateError,
    UnschedulableAwaitError,
    UnkeyableValueError,
    ReplayDivergedError,
    EnvironmentDeclarationError,
)


def _check_directly(model: Model, settings: dict[str, bool | int]) -> Result:
    """Run the Python engine; async code it can't schedule or key stops the run like untranslatable code."""
    try:
        return check(model, **settings)
    except UNCHECKABLE as error:
        print(f"tla-py can't check {model.path.name}: {error}")
        sys.exit(EXIT_UNTRANSLATABLE)


def _replay(model: Model, options: argparse.Namespace, real_code: dict[str, int], started: float) -> None:
    try:
        result = replay(
            model,
            options.replay,
            max_tasks=options.max_tasks,
            is_strict_throws=options.strict_throws,
            **real_code,
        )
    except (*UNCHECKABLE, ScheduleError, ValueError) as error:
        print(f"tla-py can't replay that schedule on {model.path.name}: {error}")
        sys.exit(EXIT_UNTRANSLATABLE)
    print(f"Replayed {len(result.trace) - 1} steps.")
    _report(model, result, time.monotonic() - started)
    sys.exit(EXIT_CODES[result.outcome])


def _explain_file(path: Path) -> dict[str, object]:
    """Report one file for --explain; a file that fails to load is reported, not fatal, so a batch goes on."""
    try:
        model = load_model(path)
    except Exception as error:
        return {"load_error": f"{type(error).__name__}: {str(error)[:300]}"}
    return {"translates": explain(model), "skipped": dict(model.skipped), "untracked_state": dict(model.untracked)}


def _declared(model: Model) -> str:
    """The properties, constraints and fair actions the model declares, for the run's first line."""
    declarations = model.declarations
    counts = [
        (len(declarations.temporal) + len(declarations.step_rules), "properties"),
        (len(declarations.constraints), "constraints"),
        (len(declarations.fairness), "fair actions"),
    ]
    named = [f"{count} {what}" for count, what in counts if count]
    return f" Declared: {', '.join(named)}." if named else ""


def _report(model: Model, result: Result, seconds: float) -> None:
    if result.outcome is Outcome.PASSED:
        print("Model checking completed. No error has been found.")
    else:
        print(f"Error: {result.message}")
    if result.trace:
        heading = (
            "The following behavior constitutes a counter-example"
            if result.lasso
            else "The behavior up to this point is"
        )
        print(f"Error: {heading}:")
        for index, step in enumerate(result.trace, start=1):
            print(f"State {index}: <{step.label.strip('<>') if step.label == INITIAL_LABEL else step.label}>")
            for name in model.shown_names if step.state else ():
                print(f"  {name} = {step.state[name]!r}")
            for name, value in step.state.items():
                if name not in model.state_names:
                    print(f"  {name} = {value!r}")
            print("  (raised)" if not step.state else "")
        if result.lasso is not None and result.lasso.back_to is None:
            print(f"State {len(result.trace) + 1}: Stuttering")
        elif result.lasso is not None:
            print(f"Back to state {result.lasso.back_to}: <{result.lasso.closing_label}>")
        if result.replay:
            print(f"Replay it: tla-py {model.path.name} --replay {shlex.quote(result.replay)}")
    print(
        f"{result.generated:,} states generated, {result.distinct:,} distinct states found, "
        f"{result.queued:,} states left on queue."
    )
    print(f"The depth of the state graph search is {result.depth}. Finished in {seconds:.2f}s.")
    if result.outcome is Outcome.PASSED and result.silent_actions:
        print(
            "These actions never changed state, so their bodies past the guard went unchecked: "
            + ", ".join(result.silent_actions)
        )

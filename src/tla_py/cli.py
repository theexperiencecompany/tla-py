"""Command line: tla-py model.py."""

import argparse
import contextlib
import json
import sys
import time
from pathlib import Path

from tla_py.checker import check
from tla_py.crosscheck import find_differences
from tla_py.model import Model, load_model
from tla_py.tasks import SharedStateError, UnschedulableAwaitError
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
    Outcome.EXCEPTION: 12,
}


def main() -> None:
    parser = argparse.ArgumentParser(prog="tla-py", description="Model check a Python file.")
    parser.add_argument("files", type=Path, nargs="+", help="a model; --explain takes several")
    parser.add_argument("--strict-throws", action="store_true", help="fail on errors the model raises itself too")
    parser.add_argument("--check-deadlock", action="store_true", help="fail on a state where no action changes state")
    parser.add_argument("--max-states", type=int, default=1_000_000, help="stop after this many distinct states")
    parser.add_argument("--max-tasks", type=int, default=2, help="async calls in flight at once (default 2)")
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
    for name, found in model.notes.items():
        for note in found:
            print(f"tla-py calls {name}: {note}")
    print(
        f"Checking {path.name}: {len(model.state_names)} state variables, "
        f"{len(model.actions)} actions, {len(model.properties)} invariants and checks, "
        f"{len(model.initial_states)} initial states."
    )
    started = time.monotonic()
    settings = {
        "is_strict_throws": options.strict_throws,
        "should_check_deadlock": options.check_deadlock,
        "max_states": options.max_states,
        "max_tasks": options.max_tasks,
    }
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


def _check_directly(model: Model, settings: dict[str, bool | int]) -> Result:
    """Run the Python engine; async code it can't schedule or key stops the run like untranslatable code."""
    try:
        return check(model, **settings)
    except (SharedStateError, UnschedulableAwaitError) as error:
        print(f"tla-py can't check {model.path.name}: {error}")
        sys.exit(EXIT_UNTRANSLATABLE)


def _explain_file(path: Path) -> dict[str, object]:
    """Report one file for --explain; a file that fails to load is reported, not fatal, so a batch goes on.

    Whatever the module prints while it loads goes to stderr, so stdout stays one JSON line per file.
    """
    with contextlib.redirect_stdout(sys.stderr):
        try:
            model = load_model(path)
        except Exception as error:
            return {"load_error": f"{type(error).__name__}: {str(error)[:300]}"}
        translates = explain(model)
    return {
        "translates": translates,
        "skipped": dict(model.skipped),
        "not_functions": dict(model.not_functions),
        "notes": {name: list(found) for name, found in model.notes.items()},
        "untracked_state": dict(model.untracked),
    }


def _report(model: Model, result: Result, seconds: float) -> None:
    if result.outcome is Outcome.PASSED:
        print("Model checking completed. No error has been found.")
    else:
        print(f"Error: {result.message}")
    if result.trace:
        print("Error: The behavior up to this point is:")
        for index, step in enumerate(result.trace, start=1):
            print(f"State {index}: <{step.label.strip('<>') if step.label == INITIAL_LABEL else step.label}>")
            for name in model.shown_names if step.state else ():
                print(f"  {name} = {step.state[name]!r}")
            print("  (raised)" if not step.state else "")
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

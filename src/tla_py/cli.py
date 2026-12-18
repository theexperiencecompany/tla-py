"""Command line: tla-py model.py."""

import argparse
import sys
import time
from pathlib import Path

from tla_py.checker import INITIAL_LABEL, Outcome, Result, check
from tla_py.model import Model, load_model

EXIT_CODES = {
    Outcome.PASSED: 0,
    Outcome.BOUND: 2,
    Outcome.DEADLOCK: 11,
    Outcome.INVARIANT: 12,
    Outcome.EXCEPTION: 12,
}


def main() -> None:
    parser = argparse.ArgumentParser(prog="tla-py", description="Model check a Python file.")
    parser.add_argument("file", type=Path)
    parser.add_argument("--strict-throws", action="store_true", help="fail on errors the model raises itself too")
    parser.add_argument("--check-deadlock", action="store_true", help="fail on a state where no action changes state")
    parser.add_argument("--max-states", type=int, default=1_000_000, help="stop after this many distinct states")
    options = parser.parse_args()

    path = options.file.resolve()
    model = load_model(path)
    for name, reason in model.skipped:
        print(f"tla-py calls no {name}: {reason}")
    for name, reason in model.untracked:
        print(f"tla-py tracks no {name} as state: {reason}")
    print(
        f"Checking {path.name}: {len(model.state_names)} state variables, "
        f"{len(model.actions)} actions, {len(model.properties)} invariants and checks, "
        f"{len(model.initial_states)} initial states."
    )
    started = time.monotonic()
    result = check(
        model,
        is_strict_throws=options.strict_throws,
        should_check_deadlock=options.check_deadlock,
        max_states=options.max_states,
    )
    _report(model, result, time.monotonic() - started)
    sys.exit(EXIT_CODES[result.outcome])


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
            f"These actions never changed state, so their bodies past the guard went unchecked: {', '.join(result.silent_actions)}"
        )

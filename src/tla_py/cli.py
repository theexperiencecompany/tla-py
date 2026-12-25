"""Command line: tla-py model.py, tla-py Spec.tla, tla-py tlapm Module.tla."""

import argparse
import contextlib
import glob
import json
import sys
from pathlib import Path

from tla_py import cli_model, tlapm
from tla_py.model import load_model
from tla_py.outside import forgetting_imports
from tla_py.recorded import Recorded, TestsError, record
from tla_py.rehearsal import has_async_code, is_scene, rehearse, tell
from tla_py.release_cache import ReleaseError
from tla_py.spec import config_shown, resolve_spec, run_spec
from tla_py.tlc_options import TlcOption, TlcOptionError, split_tlc_options
from tla_py.tlc_run import TlcLaunchError
from tla_py.translate import explain
from tla_py.verdict import Outcome

PYTHON_SUFFIX = ".py"
GLOB_CHARACTERS = frozenset("*?[")


def main(argv: list[str] | None = None) -> None:
    arguments = sys.argv[1:] if argv is None else argv
    if arguments[:1] == ["tlapm"]:
        sys.exit(tlapm.main(arguments[1:]))
    parser = _parser()
    try:
        tlc_options, rest = split_tlc_options(arguments)
    except TlcOptionError as error:
        parser.error(str(error))
    options = parser.parse_args(rest)
    files = _expand(options.files)
    if options.explain:
        for file in files:
            print(json.dumps({"file": file, **_explain_file(Path(file).resolve())}), flush=True)
        return
    recorded = None
    models = [Path(file) for file in files if file.endswith(PYTHON_SUFFIX)]
    if options.tests:
        if options.engine in ("tlc", "manyan") or options.emit_tla or tlc_options:
            parser.error("--tests checks by running the Python directly; options about TLA+ and TLC don't go with it")
        if options.tests_once and is_scene(options.replay):
            parser.error("replaying a race runs its test again several times, which --tests-once forbids")
        options.engine = "python"
        try:
            if is_scene(options.replay):
                sys.exit(_rehearse(models, options))
            recorded = _run_tests(models, options.tests)
        except TestsError as error:
            print(f"tla-py: {error}")
            sys.exit(cli_model.EXIT_COMMAND_LINE)
    codes = []
    for file in files:
        if len(files) > 1:
            print(f"Checking {file}" if file.endswith(PYTHON_SUFFIX) else _spec_header(file, tlc_options), flush=True)
        codes.append(_check_file(file, options, tlc_options, recorded))
    if options.tests and options.replay is None and not options.tests_once:
        try:
            _rehearse(models, options)
        except TestsError as error:
            print(f"tla-py: {error}")
    sys.exit(next((code for code in codes if code != 0), 0))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tla-py",
        description="Model check Python files and TLA+ specs; tla-py tlapm Module.tla proves a module.",
        epilog="TLC's options (-workers, -simulate, -depth, -config, ...) pass through; see the CLI reference.",
    )
    parser.add_argument("files", nargs="+", help="Python models (.py) and TLA+ specs (Spec, Spec.tla or Spec.cfg)")
    parser.add_argument("--strict-throws", action="store_true", help="fail on errors the model raises itself too")
    parser.add_argument("--check-deadlock", action="store_true", help="fail on a state where no action changes state")
    parser.add_argument(
        "--max-states", type=int, help="stop after this many distinct states (default 1,000,000; 20,000 for a class)"
    )
    parser.add_argument("--class", dest="only_class", metavar="NAME", help="check only this class of the file")
    parser.add_argument(
        "--tests",
        action="append",
        default=[],
        metavar="PATH",
        help="run these pytest tests first, and check the code with what they call it with; repeatable",
    )
    parser.add_argument(
        "--tests-once",
        action="store_true",
        help="with --tests, run them only once: don't look for races, which runs them again many times",
    )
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
        "--every-order",
        action="store_true",
        help="let tasks running library code run in any order too, not only asyncio's (much larger search)",
    )
    parser.add_argument(
        "--skip-orders",
        action="store_true",
        help="leave out orders of async steps that shouldn't change any result (a smaller search, a weaker pass)",
    )
    parser.add_argument(
        "--crashes",
        action="store_true",
        help="report any exception an action ends with that the model doesn't expect, even with no rules",
    )
    parser.add_argument(
        "--expect",
        action="append",
        default=[],
        metavar="EXCEPTION",
        help="with --crashes, an exception class actions may end with (a builtin, or module.Class); repeatable",
    )
    parser.add_argument(
        "--engine",
        choices=("tlc", "manyan", "python"),
        help="tlc: check with TLC, which needs Java; manyan: check the same TLA+ with Manyan, which doesn't; "
        "python: run the Python directly. By default TLC (Manyan without Java) checks what it can, "
        "and the Python is run directly for the rest",
    )
    parser.add_argument(
        "--no-cross-check",
        action="store_true",
        help="with --engine tlc or manyan, skip checking the checker's verdict against Python",
    )
    parser.add_argument("--emit-tla", type=Path, help="write the TLA+ module, its config and TLC's output here")
    parser.add_argument(
        "--frame", action="store_true", help="print the outline of a model's TLA+ (variables, actions, rules) first"
    )
    parser.add_argument(
        "--explain", action="store_true", help="print, as JSON, which functions tla-py can check and why not; no check"
    )
    return parser


def _expand(patterns: list[str]) -> list[str]:
    """Expand a quoted glob into its matches, in sorted order; a pattern that matches nothing stays as given."""
    files = []
    for pattern in patterns:
        matches = sorted(glob.glob(pattern)) if GLOB_CHARACTERS & set(pattern) else []
        files += matches or [pattern]
    return files


def _spec_header(file: str, tlc_options: list[TlcOption]) -> str:
    return f"Checking {resolve_spec(file).name} with {config_shown(resolve_spec(file), tlc_options)}"


def _run_tests(files: list[Path], tests: list[str]) -> Recorded:
    recorded = record(files, tests)
    failed = [f"{recorded.failed} failed"] * bool(recorded.failed)
    failed += [f"{recorded.unloaded} files of tests couldn't be loaded"] * bool(recorded.unloaded)
    said = f" ({', '.join(failed)})" if failed else ""
    print(f"Ran {recorded.ran:,} tests{said} to see what they call the code with.", flush=True)
    return recorded


def _rehearse(files: list[Path], options: argparse.Namespace) -> int:
    """Run the tests again to see what the files' async calls do at once; the exit code of a replayed scene."""
    if not has_async_code(files):
        return 0
    rehearsed = rehearse(files, options.tests, options.only_class or "", options.replay or "")
    tell(rehearsed, is_replay=options.replay is not None)
    return cli_model.EXIT_CODES[Outcome.INVARIANT] if rehearsed.findings else 0


def _check_file(file: str, options: argparse.Namespace, tlc_options: list[TlcOption], recorded: Recorded | None) -> int:
    if file.endswith(PYTHON_SUFFIX):
        return cli_model.check_model(Path(file), options, tlc_options, recorded)
    try:
        return run_spec(resolve_spec(file), tlc_options)
    except (TlcLaunchError, ReleaseError) as error:
        print(f"tla-py couldn't run TLC: {error}")
        return cli_model.EXIT_TLC_FAILED


def _explain_file(path: Path) -> dict[str, object]:
    """Report one file for --explain; a file that fails to load is reported, not fatal, so a batch goes on.

    Whatever the module prints while it loads goes to stderr, so stdout stays one JSON line per file.
    """
    with contextlib.redirect_stdout(sys.stderr), forgetting_imports():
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

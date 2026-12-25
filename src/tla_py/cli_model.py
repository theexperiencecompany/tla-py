"""Check one Python model from the command line: translate it, check it with TLC, cross-check with Python."""

import argparse
import builtins
import contextlib
import importlib
import shlex
import time
import warnings
from collections.abc import Callable
from pathlib import Path

from tla_py.checker import check, uses_real_code_features
from tla_py.classes import (
    ClassResult,
    UncheckableClassError,
    check_class,
    class_models,
    has_classes,
    marks_its_methods,
    most_states,
)
from tla_py.crosscheck import find_differences
from tla_py.determinism import ThreadStartError
from tla_py.display import shortened, show
from tla_py.doubts import SEARCH_SECONDS, check_rules, doubts_of, without_guesses
from tla_py.evidence import Guess
from tla_py.fingerprint import UnsupportedValueError
from tla_py.frame import frame
from tla_py.guard import CALL_ERRORS, RefusedCallError, guarded, silent
from tla_py.manyan_run import SUPPORTED_OPTIONS as MANYAN_OPTIONS
from tla_py.manyan_run import ManyanLaunchError, find_manyan
from tla_py.model import Model, ModelError, load_model
from tla_py.outside import UntrackedStateError, forgetting_imports, tracking_only_here
from tla_py.realcode import EnvironmentDeclarationError
from tla_py.recorded import Recorded
from tla_py.release_cache import ReleaseError
from tla_py.replay import ScheduleError, replay
from tla_py.tasks import ReplayDivergedError, UnkeyableValueError, UnschedulableAwaitError
from tla_py.tlc import TlcError, TranslationGapError, run_tlc
from tla_py.tlc_options import ModelTlcSettings, TlcOption, TlcOptionError, for_python_model
from tla_py.tlc_run import TlcLaunchError, find_java, java_identity
from tla_py.tracking import track
from tla_py.translate import TranslationError, translate
from tla_py.verdict import INITIAL_LABEL, ModelBehaviorError, Outcome, Result

EXIT_COMMAND_LINE = 1
EXIT_UNTRANSLATABLE = 3
EXIT_DISAGREEMENT = 4
EXIT_TLC_FAILED = 5
MAX_STATES = 1_000_000
# How many states are searched for crashes with what the tests pass: a call crashes after a few others or not at all.
SEEN_STATES = 300
_CHECKER_NAMES = {"tlc": "TLC", "manyan": "Manyan"}

EXIT_CODES = {
    Outcome.PASSED: 0,
    Outcome.BOUND: 2,
    Outcome.DEADLOCK: 11,
    Outcome.INVARIANT: 12,
    Outcome.STEP_RULE: 12,
    Outcome.EXCEPTION: 12,
    Outcome.TEMPORAL: 13,
}

UNCHECKABLE = (
    UnschedulableAwaitError,
    UnkeyableValueError,
    ReplayDivergedError,
    EnvironmentDeclarationError,
    UnsupportedValueError,
    ThreadStartError,
    UntrackedStateError,
)


class _Stop(Exception):
    """The check of this model ends here with an exit code; a run over several files goes on to the next."""

    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


def check_model(
    path: Path, options: argparse.Namespace, tlc_options: list[TlcOption], recorded: Recorded | None = None
) -> int:
    """Check one Python model, with what its project's tests called it with if they were run; return its exit code."""
    try:
        with forgetting_imports():
            return _check_model(path.resolve(), options, tlc_options, recorded)
    except _Stop as stop:
        return stop.code
    except (ModelError, ModelBehaviorError) as error:
        print(f"tla-py {error}" if str(error).startswith("can't load") else f"tla-py can't check {path.name}: {error}")
        return EXIT_UNTRANSLATABLE


def _check_model(
    path: Path, options: argparse.Namespace, tlc_options: list[TlcOption], recorded: Recorded | None
) -> int:
    try:
        tlc_settings = for_python_model(tlc_options, should_check_deadlock=options.check_deadlock)
    except TlcOptionError as error:
        print(f"tla-py: {error}")
        return EXIT_COMMAND_LINE
    try:
        with contextlib.nullcontext() if recorded is None else silent():
            model = load_model(path, recorded)
    except ModelError:
        raise
    except CALL_ERRORS as error:
        raise ModelError(f"can't load {path.name}: {type(error).__name__}: {error}") from error
    has_functions = bool(model.actions or _rules(model))
    if options.only_class:
        return _check_classes(model, options, tlc_options)
    wants_classes = options.crashes or not has_functions or recorded is not None or marks_its_methods(model)
    # A schedule names one model's calls: without --class, the functions'.
    if not wants_classes or not has_classes(model) or (has_functions and options.replay is not None):
        return _check_functions(model, options, tlc_options, tlc_settings)
    codes = []
    if has_functions:
        with tracking_only_here(model.module, model.untouched):
            codes.append(_check_functions(model, options, tlc_options, tlc_settings))
    codes.append(_check_classes(model, options, tlc_options, is_all=not has_functions or recorded is not None))
    if recorded is not None and 0 in codes:
        # Functions without a rule say nothing against the classes whose rules held, nor the other way round.
        codes = [code for code in codes if code != EXIT_UNTRANSLATABLE]
    return next((code for code in codes if code), 0)


def _rules(model: Model) -> tuple[object, ...]:
    declared = model.declarations
    return (*model.properties, *declared.temporal, *declared.step_rules)


def _check_classes(
    model: Model, options: argparse.Namespace, tlc_options: list[TlcOption], *, is_all: bool = True
) -> int:
    """Check each class on its own; is_all says nothing else in the file was checked, so one class must be."""
    if options.engine in ("tlc", "manyan") or options.emit_tla or tlc_options:
        print("tla-py checks classes by running the Python directly; options about TLA+ and TLC work only on functions")
        return EXIT_UNTRANSLATABLE if is_all else 0
    with contextlib.nullcontext() if model.recorded is None else silent():
        found = class_models(model, options.only_class)
    models, unchecked = found.models, list(found.unchecked)
    if options.only_class and not models and not unchecked:
        print(f"tla-py: {model.path.name} defines no public class {options.only_class} with public methods")
        return EXIT_COMMAND_LINE
    codes = []
    for item in models:
        try:
            code = _check_class(item, options)
            codes += [] if code is None else [code]
        except UncheckableClassError as error:
            unchecked.append((item.checked_class, str(error)))
    for name, why in unchecked:
        print(f"tla-py doesn't check the class {name}: {why}")
    if not codes:
        return EXIT_UNTRANSLATABLE if is_all else 0
    return next((code for code in codes if code), 0)


def _check_class(model: Model, options: argparse.Namespace) -> int | None:
    """Check one class; None when all tla-py could do was guess, which is no verdict."""
    name = model.checked_class
    settings, real_code = _settings(model, options)
    settings["max_states"] = options.max_states or most_states(model)
    warnings.filterwarnings("ignore", "coroutine .* was never awaited", RuntimeWarning)

    def run(tracked: Model) -> Result:
        return check(tracked, **settings, **real_code)

    if options.replay is not None:
        return _replay_class(model, options, real_code)
    _say_skipped(model)
    certain = without_guesses(model)
    if certain is None and model.recorded is not None:
        _say_notes(model)
    code = None
    if certain is not None and (certain.actions or certain.properties):
        _say_notes(certain)
        started = time.monotonic()
        if model.recorded is None:
            checked = check_class(certain, run, UNCHECKABLE)
        else:
            checked = ClassResult(*check_rules(certain, lambda whole: check_class(whole, run, UNCHECKABLE).parts()))
        for method, reason in checked.left_out:
            print(f"tla-py calls no {method}: {reason}")
        rules = len(model.properties)
        print(
            f"Checking {model.path.name}, class {name}: {len(model.initial_states)} starting objects, "
            f"{len(checked.model.actions)} methods, {rules} invariants."
            + ("" if rules else " No method is marked @tla.invariant, so this looks only for calls that crash.")
        )
        _report(checked.model, checked.result, time.monotonic() - started, replay_options=_replay_options(options))
        code = EXIT_CODES[checked.result.outcome]
    if not code and _has_guesses(model):
        if model.recorded is not None:
            settings["max_states"] = options.max_states or SEEN_STATES
        _look_further(model, lambda whole: check_class(whole, run, UNCHECKABLE).result, options)
    return code


def _replay_class(model: Model, options: argparse.Namespace, real_code: dict[str, object]) -> int:
    started = time.monotonic()

    def run(tracked: Model) -> Result:
        return replay(
            tracked, options.replay, max_tasks=options.max_tasks, is_strict_throws=options.strict_throws, **real_code
        )

    try:
        checked = check_class(model, run, UNCHECKABLE)
    except (ScheduleError, ValueError) as error:
        print(f"tla-py can't replay that schedule on the class {model.checked_class}: {error}")
        return EXIT_UNTRANSLATABLE
    _report(checked.model, checked.result, time.monotonic() - started, replay_options=_replay_options(options))
    return EXIT_CODES[checked.result.outcome]


def _has_guesses(model: Model) -> bool:
    return model.is_guessed or model.recorded is not None or any(action.is_guessed for action in model.actions)


def _say_notes(model: Model) -> None:
    """Say how the inputs of what is called were narrowed; a guess is said beside what it leads to."""
    for name, found in model.notes.items():
        for note in found:
            if not isinstance(note, Guess):
                print(f"tla-py calls {name}: {note}")


def _say_skipped(model: Model) -> None:
    for name, reason in model.skipped:
        print(f"tla-py calls no {name}: {reason}")


def _look_further(model: Model, run: Callable[[Model], Result], options: argparse.Namespace) -> None:
    """Check again with the inputs tla-py worked out, and print what only they lead to, which is no verdict."""
    if model.recorded is None:
        names = [action.name for action in model.actions if action.is_guessed or model.is_guessed]
        what = f"{len(names)} more, whose inputs it worked out from the code"
    else:
        what = f"{len(model.actions)} of {model.checked_class or model.path.name} with what the tests pass, varied"
    try:
        doubts = doubts_of(model, run)
    except (UncheckableClassError, ModelError, *UNCHECKABLE) as error:
        print(f"tla-py calls {what}, but can't follow them: {shortened(str(error))}")
        return
    if doubts.unconfirmed:
        print(f"tla-py left out {doubts.unconfirmed} crashes that plain calls, outside its search, don't repeat.")
    if not doubts.is_complete:
        print(f"tla-py stopped looking for crashes after {SEARCH_SECONDS:g} seconds: there may be more.")
    if not doubts.found:
        advice = "Type hints make them part of the verdict." if model.recorded is None else "A rule makes it a verdict."
        print(f"tla-py also called {what}: nothing to report. {advice}")
        return
    reason = "a guess may be wrong" if model.recorded is None else "no rule or test says they may not happen"
    print(f"Worth a look: tla-py also called {what}. These don't fail the check, as {reason}.")
    for doubt in doubts.found:
        steps = [step.label for step in doubt.result.trace if step.label != INITIAL_LABEL]
        print(f"  {shortened(doubt.result.message)}")
        print(f"    after {', then '.join(map(shortened, steps))}")
        for reason in doubt.goes_by:
            if not reason.is_from_tests:
                print(f"    if {reason}")
        if doubt.result.replay:
            print(f"    {_replay_command(model, doubt.result, _replay_options(options))}")
    if doubts.others:
        print(f"  and {doubts.others} more places where calls fail")


def _check_functions(
    model: Model, options: argparse.Namespace, tlc_options: list[TlcOption], tlc_settings: ModelTlcSettings
) -> int:
    if options.replay is not None:
        return _replay_guarded(model, options, tlc_options, tlc_settings)
    certain = without_guesses(model)
    has_certain = certain is not None and bool(certain.actions or _rules(certain) or options.check_deadlock)
    if not _has_guesses(model):
        return _check_certain(model, options, tlc_options, tlc_settings)
    code = _check_certain(certain, options, tlc_options, tlc_settings) if has_certain else EXIT_UNTRANSLATABLE
    if (has_certain and code != 0) or options.engine in ("tlc", "manyan") or options.emit_tla or tlc_options:
        return code
    settings, real_code = _settings(model, options)
    if model.recorded is not None:
        settings["max_states"] = options.max_states or SEEN_STATES

    def run(whole: Model) -> Result:
        with tracking_only_here(whole.module, whole.untouched):
            tracked, _ = track(whole)
            with tracked.untouched.watching():
                result = check(tracked, **{**settings, **real_code})
            tracked.untouched.verify()
            return result

    if not has_certain and model.recorded is not None:
        _say_skipped(model)
        _say_notes(model)
        print(f"Checking {model.path.name}: it has no rules, so this looks only for calls that crash.")
    elif not has_certain:
        print(f"Checking {model.path.name}: no action or rule in it is certain, only what tla-py worked out.")
    _look_further(model, run, options)
    return code


def _replay_guarded(
    model: Model, options: argparse.Namespace, tlc_options: list[TlcOption], tlc_settings: ModelTlcSettings
) -> int:
    """Replay a schedule, under the guard when it makes a call with a guessed input or one from a test."""
    guessed = {action.name for action in model.actions if action.is_guessed or model.recorded is not None}
    if not guessed & set(options.replay.replace(";", " ").split()):
        return _check_certain(model, options, tlc_options, tlc_settings)
    try:
        with guarded({}):
            return _check_certain(model, options, tlc_options, tlc_settings)
    except RefusedCallError as error:
        print(f"tla-py stopped that schedule on {model.path.name}: {error}")
        return EXIT_UNTRANSLATABLE


def _check_certain(
    model: Model, options: argparse.Namespace, tlc_options: list[TlcOption], tlc_settings: ModelTlcSettings
) -> int:
    path = model.path
    model, tracked = track(model)
    for name in tracked:
        print(f"tla-py tracks {name} as state: this model's calls change it")
    _say_skipped(model)
    for name, reason in model.untracked:
        print(f"tla-py tracks no {name} as state: {reason}")
    _say_notes(model)
    if options.frame:
        print(frame(model, should_check_deadlock=options.check_deadlock), end="")
    print(
        f"Checking {path.name}: {len(model.state_names)} state variables, "
        f"{len(model.actions)} actions, {len(model.properties)} invariants and checks, "
        f"{len(model.initial_states)} initial states." + _declared(model)
    )
    started = time.monotonic()
    settings, real_code = _settings(model, options)
    if options.replay is not None:
        return _replay(model, options, real_code, started)
    rules = _rules(model)
    if not model.actions and not rules and not options.check_deadlock:
        print(f"tla-py can't check {path.name}: no actions or rules found. Define them at module level.")
        return EXIT_UNTRANSLATABLE
    for name, reason in model.unmarked_rules:
        print(
            f"tla-py doesn't check {name} as an invariant: it returns bool and takes no parameters, but it {reason}. "
            "Mark it @tla.action if that is what it is; an invariant only reads state"
        )
    if model.unmarked_rules and not rules and not options.crashes and not options.check_deadlock:
        print(f"tla-py can't check {path.name}: that leaves it no rules to check.")
        return EXIT_UNTRANSLATABLE
    engine = options.engine or _default_engine(tlc_options)
    if engine == "manyan" and (unsupported := sorted({o.name for o in tlc_options} - MANYAN_OPTIONS)):
        print(f"tla-py: Manyan takes only -workers and -deadlock of TLC's options, not {', '.join(unsupported)}")
        return EXIT_COMMAND_LINE
    if engine in ("tlc", "manyan") and options.crashes:
        print("Crash mode runs the Python directly: the TLA+ translation can't tell one exception from another.")
        engine = "python"
    if engine in ("tlc", "manyan") and uses_real_code_features(model):
        why = "keeps state in other files" if tracked else "declares an environment or max_calls"
        if options.engine or options.emit_tla:
            print(f"tla-py can't check {path.name} with {_CHECKER_NAMES[engine]}: it {why}.")
            print("Run it with --engine python to check it by running the Python directly.")
            return EXIT_UNTRANSLATABLE
        print(
            f"This model {why}, which the TLA+ translation doesn't cover: checking it by running the Python directly."
        )
        engine = "python"
    if engine == "python" and tlc_options:
        print("tla-py: TLC's options apply only when TLC checks the model; this one runs on the Python engine")
        return EXIT_COMMAND_LINE

    def run_the_python() -> int:
        checked = model
        if model.recorded is None:
            result = _check_directly(model, {**settings, **real_code})
        else:
            checked, result, left_out = check_rules(
                model, lambda rest: (rest, _check_directly(rest, {**settings, **real_code}), ())
            )
            for name, reason in left_out:
                print(f"tla-py calls no {name}: {reason}")
        _report(checked, result, time.monotonic() - started, replay_options=_replay_options(options))
        return EXIT_CODES[result.outcome]

    if engine == "python":
        return run_the_python()
    try:
        # A simulation counts no distinct states, so TLC can't stop it at --max-states; -depth bounds it instead.
        spec = translate(
            model, **{**settings, "max_states": None if tlc_settings.is_simulation else settings["max_states"]}
        )
        run = run_tlc(
            model,
            spec,
            is_strict_throws=options.strict_throws,
            workdir=options.emit_tla,
            max_tasks=options.max_tasks,
            settings=tlc_settings,
            checker=engine,
        )
    except (TranslationError, TranslationGapError) as error:
        print(f"tla-py can't check {path.name} with {_CHECKER_NAMES[engine]}: {error}")
        if options.engine is None and not tlc_options and not options.emit_tla:
            print("Checking it by running the Python directly instead.")
            return run_the_python()
        print("Run it with --engine python to check it by running the Python directly.")
        return EXIT_UNTRANSLATABLE
    except (TlcError, ReleaseError) as error:
        print(f"tla-py couldn't run {_CHECKER_NAMES[engine]}: {error}")
        if isinstance(error, ReleaseError) and options.engine is None and not tlc_options and not options.emit_tla:
            print("Checking it by running the Python directly instead.")
            return run_the_python()
        return EXIT_TLC_FAILED
    if options.emit_tla:
        (options.emit_tla / "tlc-output.txt").write_text(run.output)
    if tlc_settings.is_simulation:
        print(
            "Not cross-checked: a simulation samples behaviours, so it can't be compared with the exhaustive "
            "Python search. A trace it finds is still replayed on the real Python."
        )
    elif not options.no_cross_check:
        direct = _check_directly(model, settings)
        differences = find_differences(model, direct, run.result)
        if differences:
            checker = _CHECKER_NAMES[engine]
            print(f"tla-py bug: {checker}'s verdict on the TLA+ translation disagrees with running the Python:")
            for difference in differences:
                print(f"  {difference}")
            return EXIT_DISAGREEMENT
        run.result.silent_actions = direct.silent_actions
    _report(model, run.result, time.monotonic() - started, is_simulation=tlc_settings.is_simulation)
    return EXIT_CODES[run.result.outcome]


def _settings(model: Model, options: argparse.Namespace) -> tuple[dict[str, object], dict[str, object]]:
    """The options every engine takes, and those only the Python engine does."""
    settings: dict[str, object] = {
        "is_strict_throws": options.strict_throws,
        "should_check_deadlock": options.check_deadlock,
        "max_states": options.max_states or MAX_STATES,
        "max_tasks": options.max_tasks,
    }
    real_code: dict[str, object] = {"max_faults": options.max_faults, "max_clock_steps": options.max_clock_steps}
    if options.every_order:
        real_code["every_order"] = True
    if not options.every_state and options.replay is None:
        real_code["skip_orders"] = True
    if options.crashes:
        try:
            expected = tuple(_exception_class(name, model) for name in options.expect)
        except ValueError as error:
            print(f"tla-py: {error}")
            raise _Stop(EXIT_COMMAND_LINE) from error
        real_code |= {"crashes": True, "expected": expected}
    elif options.expect:
        print("tla-py: --expect names exceptions --crashes accepts; add --crashes")
        raise _Stop(EXIT_COMMAND_LINE)
    return settings, real_code


def _default_engine(tlc_options: list[TlcOption]) -> str:
    """TLC, or Manyan when Java doesn't start and Manyan is installed; an option only TLC takes asks for TLC."""
    if {option.name for option in tlc_options} - MANYAN_OPTIONS:
        return "tlc"
    try:
        java_identity(find_java())
    except TlcLaunchError:
        try:
            find_manyan()
        except ManyanLaunchError:
            return "tlc"
        return "manyan"
    return "tlc"


def _exception_class(name: str, model: Model) -> type[BaseException]:
    """Resolve an --expect name: a builtin, a name in the model module, or module.Class."""
    module_name, _, attribute = name.rpartition(".")
    if module_name:
        try:
            found = getattr(importlib.import_module(module_name), attribute, None)
        except ImportError:
            found = None
    else:
        found = getattr(model.module, name, None) or getattr(builtins, name, None)
    if not (isinstance(found, type) and issubclass(found, BaseException)):
        raise ValueError(f"--expect {name} names no exception class (use a builtin, a model name, or module.Class)")
    return found


def _check_directly(model: Model, settings: dict[str, object]) -> Result:
    """Run the Python engine; async code it can't schedule or key stops the run like untranslatable code."""
    # Discarded replays leave coroutines the code made to await later; the collector would warn about each.
    warnings.filterwarnings("ignore", "coroutine .* was never awaited", RuntimeWarning)
    try:
        with model.untouched.watching():
            result = check(model, **settings)
        model.untouched.verify()
        return result
    except UNCHECKABLE as error:
        print(f"tla-py can't check {model.path.name}: {error}")
        raise _Stop(EXIT_UNTRANSLATABLE) from error


def _replay(model: Model, options: argparse.Namespace, real_code: dict[str, int], started: float) -> int:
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
        return EXIT_UNTRANSLATABLE
    print(f"Replayed {len(result.trace) - 1} steps.")
    _report(model, result, time.monotonic() - started)
    return EXIT_CODES[result.outcome]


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


def _replay_options(options: argparse.Namespace) -> str:
    """The options of this run that decide what its schedule means, as a replay must be given them again."""
    chosen = ["--crashes"] * options.crashes + ["--strict-throws"] * options.strict_throws
    chosen += ["--every-order"] * options.every_order
    chosen += [f"--expect {shlex.quote(name)}" for name in options.expect]
    return "".join(f" {option}" for option in chosen)


def _replay_command(model: Model, result: Result, options: str) -> str:
    same = f"{f' --class {model.checked_class}' if model.checked_class else ''}{options}"
    return f"tla-py {model.path.name}{same} --replay {shlex.quote(result.replay)}"


def _report(
    model: Model, result: Result, seconds: float, *, is_simulation: bool = False, replay_options: str = ""
) -> None:
    if result.outcome is Outcome.PASSED and is_simulation:
        print("Simulation found no error. It samples behaviours at random, so this is not a proof.")
    elif result.outcome is Outcome.PASSED:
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
                print(f"  {name} = {show(step.state[name])}")
            for name, value in step.state.items():
                if name not in model.state_names:
                    print(f"  {name} = {show(value)}")
            print("  (raised)" if not step.state else "")
        if result.lasso is not None and result.lasso.back_to is None:
            print(f"State {len(result.trace) + 1}: Stuttering")
        elif result.lasso is not None:
            print(f"Back to state {result.lasso.back_to}: <{result.lasso.closing_label}>")
        if result.replay:
            print(f"Replay it: {_replay_command(model, result, replay_options)}")
    if is_simulation:
        print(f"{result.generated:,} states generated.")
    else:
        print(
            f"{result.generated:,} states generated, {result.distinct:,} distinct states found, "
            f"{result.queued:,} states left on queue."
        )
    print(f"The depth of the state graph search is {result.depth}. Finished in {seconds:.2f}s.")
    if result.skipped_steps:
        print(
            f"Skipped {result.skipped_steps:,} steps, as the order they come in can't change any result. "
            "--every-state takes them all."
        )
    if result.may_be_shorter:
        print("There may be a shorter way there: the search for the shortest one stopped at --max-states.")
    if result.why_every_order:
        print(f"Took async steps in every order: {result.why_every_order}.")
    if result.outcome is Outcome.PASSED and result.silent_actions:
        print(
            "These actions never changed state, so their bodies past the guard went unchecked: "
            + ", ".join(result.silent_actions)
        )

"""Check random models with TLC and with Python; every disagreement is a tla-py bug.

Usage: python -m tests.fuzz.run START COUNT OUTPUT_DIR [async|env|objects|heap|heap-async|props|props-async|orders]
With async, the models' actions are async functions and up to two tasks are in flight.
With props (props-async), sync (async) models also declare liveness properties, an always rule,
fair actions and constraints; a liveness verdict's detail line names both lassos' lengths and shapes.
With env, each model does I/O through a declared stand-in with faults on; the direct engine's verdict on
it must match its desugared twin's, and the twin is cross-checked against TLC as an async model is.
With objects, the models hold class instances, dataclasses and Enums, and use keywords and decorators.
With heap, the models share lists, dicts and sets between names, containers and calls and change them in
place; heap-async does the same in async actions that await while they hold a shared container.
With orders, async models that talk to Redis are searched twice by the Python engine, taking every order of steps and
skipping the orders that shouldn't matter: the verdict and the trace must be the same. Then every two steps it takes to
share nothing are looked up in both orders (diamonds.py). With a limit on the states that stops the search of every
order, the search that then skips orders must report no bug that isn't there, and never a pass. A search that also tells
apart two Redis servers whose keys were made in another order must say the same too. At the end it prints
how many models used each kind of state, how many of those had orders skipped, and how many had a bug that some orders
miss, which skipping could lose.
Writes one line per seed to OUTPUT_DIR/results.tsv and keeps the source of every
seed that disagrees, fails to translate, or crashes, so it can be replayed.
"""

import sys
import time
import traceback
from pathlib import Path
from unittest import mock

from tests.fuzz.diamonds import misjudged_pairs
from tests.fuzz.generate import generate, generate_async, generate_objects
from tests.fuzz.generate_env import generate_env
from tests.fuzz.generate_heap import generate_heap
from tests.fuzz.generate_orders import USES, generate_orders, uses
from tests.fuzz.generate_properties import generate_with_properties
from tests.fuzz.one_order import some_orders_miss_it
from tla_py import async_check, orders
from tla_py.checker import check
from tla_py.crosscheck import find_differences
from tla_py.fingerprint import UnsupportedValueError
from tla_py.model import Model, load_model
from tla_py.outside import forgetting_imports
from tla_py.search import Search
from tla_py.tasks import ReplayDivergedError, UnkeyableValueError, UnschedulableAwaitError
from tla_py.tlc import TranslationGapError, run_tlc
from tla_py.translate import TranslationError, translate
from tla_py.verdict import ModelBehaviorError, Outcome, Result

# How much of a model's states the check of pairs of steps goes through.
MAX_PAIRED_STATES = 400
# How many states a model must have to be searched once more with a limit that stops the search.
MIN_STATES = 30
ASSUMPTIONS = async_check.Assumptions
REFUSALS = (UnschedulableAwaitError, UnsupportedValueError, ModelBehaviorError)
SETTINGS = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 20_000, "max_tasks": 2}


def main() -> None:
    start, count, output = int(sys.argv[1]), int(sys.argv[2]), Path(sys.argv[3])
    mode = sys.argv[4] if len(sys.argv) > 4 else ""
    makers = {
        "async": generate_async,
        "objects": generate_objects,
        "heap": generate_heap,
        "heap-async": lambda seed: generate_heap(seed, is_async=True),
        "props": generate_with_properties,
        "props-async": lambda seed: generate_with_properties(seed, is_async=True),
    }
    make = makers.get(mode, generate)
    output.mkdir(parents=True, exist_ok=True)
    with (output / "results.tsv").open("a") as results:
        for seed in range(start, start + count):
            source = output / "models" / f"seed_{seed}.py"
            twin = output / "models" / f"seed_{seed}_twin.py"
            source.parent.mkdir(exist_ok=True)
            settings = SETTINGS
            if mode == "orders":
                source_text, settings = generate_orders(seed)
                source.write_text(source_text)
            elif mode == "env":
                env_source, twin_source = generate_env(seed)
                source.write_text(env_source)
                twin.write_text(twin_source)
            else:
                source.write_text(make(seed))
            started = time.monotonic()
            try:
                if mode == "env":
                    verdict, detail = _compare_env(load_model(source), load_model(twin), output / "work" / str(seed))
                elif mode == "orders":
                    verdict, detail = _compare_orders(source, settings)
                else:
                    verdict, detail = _compare(load_model(source), output / "work" / str(seed))
            except Exception as error:
                verdict = "CRASH"
                detail = f"{type(error).__name__}: {str(error).splitlines()[0][:200]}"
                (output / f"crash_{seed}.txt").write_text(traceback.format_exc())
            if verdict in ("agree", "refused", "bound"):
                source.unlink()
                twin.unlink(missing_ok=True)
            results.write(f"{seed}\t{verdict}\t{time.monotonic() - started:.2f}\t{detail}\n")
            results.flush()
    if mode == "orders":
        _tally(output / "results.tsv")
    (output / "DONE").touch()


def _compare_orders(source: Path, settings: dict[str, object]) -> tuple[str, str]:
    """Search a model with every order of its steps and without those that shouldn't matter; both must say the same."""
    found: list[Result | Exception] = []
    # What the search that skips orders found by itself: check() asks the other one whenever that isn't a pass.
    alone: list[Outcome] = []

    def search_fewer_orders(search: Search) -> Result:
        result = orders.search_fewer_orders(search)
        alone.append(result.outcome)
        return result

    for skip_orders in (False, True):
        try:
            with forgetting_imports(), mock.patch.object(async_check, "search_fewer_orders", search_fewer_orders):
                found.append(check(load_model(source), **settings, skip_orders=skip_orders))
        except (*REFUSALS, UnkeyableValueError, ReplayDivergedError) as error:
            found.append(error)
    every, fewer = found
    if isinstance(every, Exception) or isinstance(fewer, Exception):
        if type(every) is type(fewer):
            return "refused", type(every).__name__
        return "DISAGREE", f"every order {_said(every)}, fewer {_said(fewer)}"
    is_bound = every.outcome is Outcome.BOUND
    if not is_bound and _said(every) != _said(fewer):
        return "DISAGREE", f"every order {_said(every)}, fewer {_said(fewer)}"
    with forgetting_imports(), mock.patch.object(async_check, "Assumptions", _telling_key_order_apart):
        apart = check(load_model(source), **settings)
    if apart.outcome is not Outcome.BOUND and _said(apart) != _said(every):
        return "DISAGREE", f"with the order keys were made in {_said(apart)}, without {_said(every)}"
    with forgetting_imports():
        pairs, wrong = misjudged_pairs(load_model(source), {**settings, "max_states": MAX_PAIRED_STATES})
    if wrong:
        return "MISJUDGED", f"{len(wrong)} of {pairs} pairs of steps: {wrong[0]}"
    states = f"{every.distinct} states ({apart.distinct} by the order of keys), "
    states += f"{fewer.distinct} with {fewer.skipped_steps or 0} steps skipped"
    if not is_bound and every.distinct > MIN_STATES:
        with forgetting_imports():
            limits = {**settings, "max_states": every.distinct // 3}
            past = check(load_model(source), **limits, looks_past_bound=True)
        if past.outcome is not Outcome.BOUND and (past.outcome is Outcome.PASSED or every.outcome is Outcome.PASSED):
            return "DISAGREE", f"every order {_said(every)}, past the limit {_said(past)}"
        states += ", a bug found past the limit" if past.may_be_shorter else ""
    bug = "no bug"
    if not is_bound and every.outcome is not Outcome.PASSED:
        with forgetting_imports():
            bug = SOME if some_orders_miss_it(lambda: load_model(source), settings) else "a bug in every order tried"
    skipping = f"skipping alone: {alone[-1]}" if alone else "took every order"
    drawn = ", ".join(uses(source.read_text()))
    return "bound" if is_bound else "agree", f"{every.outcome} {states}, {pairs} pairs; {bug}; {skipping}; {drawn}"


SOME = "a bug some orders miss"


def _tally(results: Path) -> None:
    """Print, for each kind of state, how many models use it, skip orders, have a bug some orders miss, or both."""
    compared = [line.split("\t")[3].split("; ") for line in results.read_text().splitlines() if "\tagree\t" in line]
    rows = [("all", [(bug, how) for _, bug, how, _ in compared])]
    rows += [(kind, [(bug, how) for _, bug, how, drawn in compared if kind in drawn]) for kind in USES]
    for kind, models in rows:
        missed = sum(bug == SOME for bug, _ in models)
        skipped = sum(how.startswith("skipping alone") for _, how in models)
        both = sum(bug == SOME and how.startswith("skipping alone") for bug, how in models)
        print(f"TALLY\t{kind}\t{len(models)}\t{skipped}\t{missed}\t{both}")


def _telling_key_order_apart(*, is_skipping: bool, **_: bool) -> async_check.Assumptions:
    return ASSUMPTIONS(is_skipping, key_order_matters=True)


def _said(found: Result | Exception) -> str:
    """A verdict with what it is about and the steps that lead there."""
    if isinstance(found, Exception):
        return f"{type(found).__name__}: {found}"
    return " / ".join([found.outcome, found.message, *(step.label for step in found.trace)])


def _compare(model: Model, work: Path) -> tuple[str, str]:
    """Run both engines; code both refuse is "refused", code only one refuses is a finding."""
    try:
        direct = check(model, **SETTINGS)
    except (UnschedulableAwaitError, UnsupportedValueError) as error:
        direct = error
    try:
        spec = translate(model, **SETTINGS)
    except TranslationError as error:
        spec = error
    if isinstance(direct, Exception) or isinstance(spec, Exception):
        if isinstance(direct, Exception) and isinstance(spec, Exception):
            return "refused", f"{type(direct).__name__} / {spec}"[:200]
        refused = direct if isinstance(direct, Exception) else spec
        side = "python" if isinstance(direct, Exception) else "tla"
        return f"REFUSED-{side.upper()}-ONLY", f"{type(refused).__name__}: {refused}"[:200]
    try:
        tlc = run_tlc(model, spec, is_strict_throws=False, workdir=work, max_tasks=2).result
    except TranslationGapError as error:
        # TLC reached code tla-py stops at as it runs: a refusal, never a verdict that could be wrong.
        return "refused", f"TLC stopped at a gap: {error}".splitlines()[0][:200]
    differences = find_differences(model, direct, tlc)
    detail = f"{direct.outcome} {direct.distinct}"
    if direct.outcome is Outcome.TEMPORAL and tlc.outcome is Outcome.TEMPORAL:
        detail += f" lasso python {_lasso_shape(direct)} tlc {_lasso_shape(tlc)}"
    return ("DISAGREE" if differences else "agree"), "; ".join(differences) or detail


def _lasso_shape(result: Result) -> str:
    """A lasso's property, length and loop: back to state N, or stuttering."""
    back_to = result.lasso.back_to if result.lasso is not None else None
    return f"{result.property_name}:{len(result.trace)}:{'stutter' if back_to is None else back_to}"


def _compare_env(model: Model, twin: Model, work: Path) -> tuple[str, str]:
    """The stand-in model against its desugared twin: same verdict, shortest traces of one length."""
    direct = check(model, **SETTINGS, max_faults=1)
    twin_verdict, twin_detail = _compare(twin, work)
    if twin_verdict != "agree":
        return f"TWIN-{twin_verdict}", twin_detail
    expected = check(twin, **SETTINGS)
    if Outcome.BOUND in (direct.outcome, expected.outcome) and direct.outcome is not expected.outcome:
        # The twin carries its fault choices as arguments, so it reaches the state bound sooner; inconclusive.
        return "bound", f"environment {direct.outcome}, twin {expected.outcome}"
    if direct.outcome is not expected.outcome:
        return "DISAGREE", f"outcome: environment {direct.outcome}, twin {expected.outcome}"
    if len(direct.trace) != len(expected.trace):
        return "DISAGREE", f"shortest trace: environment {len(direct.trace)} steps, twin {len(expected.trace)} steps"
    return "agree", f"{direct.outcome} {direct.distinct}/{expected.distinct}"


if __name__ == "__main__":
    main()

"""Properties, fairness and constraints: the TLA-ts doc examples, in both engines, and the lasso check itself."""

from pathlib import Path

import pytest

from tla_py.checker import check
from tla_py.crosscheck import find_differences
from tla_py.liveness import lasso_differences
from tla_py.model import ModelError, load_model
from tla_py.tlc import run_tlc
from tla_py.translate import TranslationError, translate
from tla_py.verdict import Lasso, Outcome, Result

MODELS = Path(__file__).parent / "models" / "properties"
SETTINGS = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 10_000}

# model: (outcome, property, labels after the initial state, where the lasso goes back to: None stutters)
EXPECTED: dict[str, tuple[Outcome, str, list[str], int | None]] = {
    "job": (Outcome.TEMPORAL, "finishes", ["start()"], None),
    "job_finish_fair": (Outcome.TEMPORAL, "finishes", [], None),
    "flaky_send": (Outcome.TEMPORAL, "delivers", ["flap()"], 1),
    "light": (Outcome.TEMPORAL, "stays_green", ["toggle()"], 1),
    "unfair_leads_to": (Outcome.TEMPORAL, "has_request", ["request()"], None),
    "never_decreases": (Outcome.STEP_RULE, "never_decreases", ["step(1)", "step(2)", "step(2)", "reset()"], None),
    "boundary": (Outcome.INVARIANT, "", ["increment()", "increment()", "increment()"], None),
    "async_job": (Outcome.TEMPORAL, "finishes", ["work() [task 1]"], None),
    "public_target": (Outcome.INVARIANT, "", [], None),
    # Regression: the prefix must pass the first trigger (x = 0) to reach the one that breaks leads_to (x = 2).
    "late_trigger": (Outcome.TEMPORAL, "is_even", ["advance()", "advance()", "advance()"], None),
}
PASSING = {
    # eventually P is judged from the first state: holding there, a behaviour that loses P forever still passes.
    "done_at_start": 2,
    "job_fair": 3,
    "flaky_send_strong": 4,
    "light_repeats": 2,
    "fair_leads_to": 3,
    "small_counter": 3,
}
ALL = sorted(path.stem for path in MODELS.glob("*.py"))


def _check(name: str) -> Result:
    return check(load_model(MODELS / f"{name}.py"), **SETTINGS)


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_python_engine_finds_the_counterexample_tla_ts_documents(name: str):
    outcome, prop, labels, back_to = EXPECTED[name]
    result = _check(name)
    assert result.outcome is outcome, result.message
    assert result.property_name == prop
    assert [step.label for step in result.trace[1:]] == labels
    if outcome is Outcome.TEMPORAL:
        assert result.lasso is not None
        assert result.lasso.back_to == back_to
        assert lasso_differences(result.graph, prop, result.lasso) == ""
    else:
        assert result.lasso is None


@pytest.mark.parametrize("name", sorted(PASSING))
def test_python_engine_passes_fair_models(name: str):
    result = _check(name)
    assert result.outcome is Outcome.PASSED, result.message
    assert result.distinct == PASSING[name]


def test_fairness_turns_a_failing_eventually_into_a_pass():
    assert _check("job").outcome is Outcome.TEMPORAL
    assert _check("job_fair").outcome is Outcome.PASSED


def test_leads_to_fails_only_without_fairness():
    assert _check("unfair_leads_to").outcome is Outcome.TEMPORAL
    assert _check("fair_leads_to").outcome is Outcome.PASSED


def test_strong_fairness_runs_an_action_a_flapping_guard_keeps_disabling():
    assert _check("flaky_send").outcome is Outcome.TEMPORAL
    assert _check("flaky_send_strong").outcome is Outcome.PASSED


def test_always_eventually_holds_on_a_loop_that_eventually_always_fails_on():
    assert _check("light_repeats").outcome is Outcome.PASSED
    assert _check("light").property_name == "stays_green"


def test_fair_async_task_is_started_and_resumed():
    assert _check("async_job").outcome is Outcome.TEMPORAL
    assert _check("async_job_fair").outcome is Outcome.PASSED


def test_async_lost_update_breaks_leads_to_even_when_fair():
    result = _check("async_lost_update")
    assert result.outcome is Outcome.TEMPORAL
    assert result.property_name == "both_started"
    assert result.lasso is not None
    assert lasso_differences(result.graph, "both_started", result.lasso) == ""


def test_async_stale_write_breaks_an_always_rule():
    result = _check("async_counter")
    assert result.outcome is Outcome.STEP_RULE
    assert result.property_name == "never_decreases"
    assert result.trace[-1].state["count"] < result.trace[-2].state["count"]


def test_async_lock_keeps_the_count_and_settles():
    result = _check("async_lock")
    assert result.outcome is Outcome.PASSED, result.message


def test_constraint_still_checks_invariants_on_the_state_it_cuts_at():
    result = _check("boundary")
    assert result.outcome is Outcome.INVARIANT
    assert result.trace[-1].state["count"] == 3


def test_interpreter_error_in_a_property_fails_the_check():
    result = _check("raising_predicate")
    assert result.outcome is Outcome.EXCEPTION
    assert result.message.startswith("Check first_is_one raised IndexError")


def test_lasso_check_rejects_a_loop_that_neglects_a_fair_action():
    fair = _check("job_fair")
    stalled = _check("job")
    assert stalled.lasso is not None
    # Stalling while running is a counterexample only while finish may be neglected.
    assert lasso_differences(stalled.graph, "finishes", stalled.lasso) == ""
    problem = lasso_differences(fair.graph, "finishes", stalled.lasso)
    assert problem == "the loop neglects the fair action finish"


def test_lasso_check_rejects_a_lasso_that_satisfies_the_property():
    result = _check("job")
    assert result.lasso is not None
    keys = list(result.graph.edges)
    done = next(key for key in keys if "finishes" in result.graph.holding[key])
    lasso = Lasso(None, "", (*result.lasso.keys, done))
    assert lasso_differences(result.graph, "finishes", lasso) != ""


@pytest.mark.parametrize(
    ("source", "complaint"),
    [
        ("@tla.always\ndef rule() -> bool:\n    return True\n", "take the state before the step"),
        ("@tla.eventually\ndef soon(x: int) -> bool:\n    return True\n", "can't take parameters"),
        ("@tla.fair\ndef holds() -> bool:\n    return n == 0\n", "no action"),
        (
            "def _target(x: int) -> bool:\n    return True\n\n"
            "@tla.leads_to(_target)\ndef p() -> bool:\n    return True\n",
            "without parameters",
        ),
    ],
)
def test_misdeclared_functions_are_refused(source: str, complaint: str, tmp_path: Path):
    path = tmp_path / "bad.py"
    path.write_text("import tla_py as tla\n\nn = 0\n\n\ndef bump() -> None:\n    global n\n    n = 1\n\n\n" + source)
    with pytest.raises(ModelError, match=complaint):
        load_model(path)


def test_before_is_read_only_by_attribute(tmp_path: Path):
    path = tmp_path / "bare.py"
    path.write_text(
        "import tla_py as tla\n\nn = 0\n\n\ndef bump() -> None:\n    global n\n    n = 1\n\n\n"
        "@tla.always\ndef rule(before: tla.Before) -> bool:\n    return before is not None\n"
    )
    with pytest.raises(TranslationError, match="only as before"):
        translate(load_model(path), **SETTINGS)


@pytest.mark.parametrize("name", ALL)
def test_tlc_agrees_with_python(name: str, tmp_path: Path):
    model = load_model(MODELS / f"{name}.py")
    direct = check(model, **SETTINGS)
    tlc = run_tlc(model, translate(model, **SETTINGS), is_strict_throws=False, workdir=tmp_path).result
    assert tlc.outcome is direct.outcome
    assert find_differences(model, direct, tlc) == []


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_tlc_prints_the_counterexample_tla_ts_documents(name: str, tmp_path: Path):
    outcome, prop, labels, back_to = EXPECTED[name]
    model = load_model(MODELS / f"{name}.py")
    tlc = run_tlc(model, translate(model, **SETTINGS), is_strict_throws=False, workdir=tmp_path).result
    assert tlc.outcome is outcome
    assert tlc.property_name == prop
    assert [step.label for step in tlc.trace[1:]] == labels
    assert (tlc.lasso.back_to if tlc.lasso else None) == back_to


REALCODE = Path(__file__).parent / "models" / "realcode"


def _check_real_code(name: str, max_faults: int) -> Result:
    model = load_model(REALCODE / f"{name}.py")
    return check(model, **SETTINGS, max_tasks=2, max_faults=max_faults, max_clock_steps=1)


def test_real_code_delivery_runs_when_io_never_fails():
    assert _check_real_code("dispatch_eventually_runs", max_faults=0).outcome is Outcome.PASSED


def test_real_code_fault_strands_the_claim_so_the_call_never_runs():
    result = _check_real_code("dispatch_eventually_runs", max_faults=1)
    assert result.outcome is Outcome.TEMPORAL
    assert result.property_name == "runs"
    assert result.lasso is not None
    assert lasso_differences(result.graph, "runs", result.lasso) == ""
    assert any("injected" in step.label for step in result.trace)


def test_real_code_releasing_the_claim_still_loses_the_call_to_a_retry_that_checked_first():
    result = _check_real_code("dispatch_releasing_eventually_runs", max_faults=1)
    assert result.outcome is Outcome.TEMPORAL
    assert result.lasso is not None
    assert lasso_differences(result.graph, "runs", result.lasso) == ""
    labels = [step.label for step in result.trace]
    retry_gives_up = labels.index("I/O answers [task 2]: redis SET dispatch:c1:t1 1 NX EX 600 -> None")
    assert retry_gives_up < labels.index("I/O answers [task 1]: redis DEL dispatch:c1:t1 -> 1")

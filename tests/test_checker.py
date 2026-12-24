from pathlib import Path

import pytest

from tla_py.checker import check
from tla_py.model import load_model
from tla_py.verdict import ModelBehaviorError, Outcome

ROOT = Path(__file__).parent
MODELS = ROOT / "models"
EXAMPLES = ROOT.parent / "examples"


def run(path: Path, *, is_strict_throws: bool = False, should_check_deadlock: bool = False):
    model = load_model(path)
    return check(
        model, is_strict_throws=is_strict_throws, should_check_deadlock=should_check_deadlock, max_states=10_000
    )


def labels(result) -> list[str]:
    return [step.label for step in result.trace]


def test_counter_fails_after_three_increments():
    result = run(EXAMPLES / "counter.py")
    assert result.outcome is Outcome.INVARIANT
    assert labels(result)[1:] == ["increment()"] * 3


def test_bank_with_int_amount_finds_negative_transfer():
    result = run(EXAMPLES / "bank.py")
    assert result.outcome is Outcome.INVARIANT
    assert labels(result)[-1].endswith("-3)")


def test_bank_with_literal_amount_passes_with_five_states():
    result = run(MODELS / "bank_fixed.py")
    assert result.outcome is Outcome.PASSED
    assert result.distinct == 5


def test_deposit_race_is_found_in_four_steps():
    result = run(EXAMPLES / "deposit.py")
    assert result.outcome is Outcome.INVARIANT
    assert labels(result)[1:] == ["read('alice')", "read('bob')", "write('alice')", "write('bob')"]


def test_deposit_with_compare_and_retry_passes():
    assert run(MODELS / "deposit_fixed.py").outcome is Outcome.PASSED


def test_check_fails_on_interpreter_error():
    result = run(EXAMPLES / "accounts.py")
    assert result.outcome is Outcome.EXCEPTION
    assert "StopIteration" in result.message


def test_own_raise_passes_unless_strict():
    assert run(MODELS / "user_throw.py").outcome is Outcome.PASSED
    strict = run(MODELS / "user_throw.py", is_strict_throws=True)
    assert strict.outcome is Outcome.EXCEPTION
    assert "no accounts left" in strict.message


def test_unset_state_starts_at_every_value_of_its_type():
    model = load_model(MODELS / "unset.py")
    assert len(model.initial_states) == 6
    result = run(MODELS / "unset.py")
    assert result.outcome is Outcome.INVARIANT
    assert result.trace[-1].state == {"lock": True, "holder": None}


def test_zero_argument_writer_returning_bool_is_an_action():
    model = load_model(MODELS / "try_lock.py")
    assert [action.name for action in model.actions] == ["try_lock", "unlock"]
    assert run(MODELS / "try_lock.py").outcome is Outcome.PASSED


def test_invariant_that_changes_state_fails_loud():
    with pytest.raises(ModelBehaviorError, match="push_two changed state"):
        run(MODELS / "hidden_write.py")


def test_deadlock_only_fails_when_asked():
    assert run(MODELS / "stuck.py").outcome is Outcome.PASSED
    assert run(MODELS / "stuck.py", should_check_deadlock=True).outcome is Outcome.DEADLOCK


def test_unfingerprintable_constant_is_untracked_not_a_crash():
    model = load_model(MODELS / "untracked.py")
    assert [name for name, _ in model.untracked] == ["HANDLERS"]
    assert "QUEUE" in model.state_names
    result = check(model, is_strict_throws=False, should_check_deadlock=False, max_states=10_000)
    assert result.outcome is Outcome.INVARIANT


def test_relative_imports_keyword_only_and_non_function_exports():
    model = load_model(MODELS / "pkg" / "relative.py")
    assert [name for name, _reason in model.not_functions] == ["exported_text"]
    result = check(model, is_strict_throws=False, should_check_deadlock=False, max_states=10_000)
    assert result.outcome is Outcome.EXCEPTION
    assert "AssertionError" in result.message
    assert any("keyword_only(amount=" in label for label in labels(result))


def test_own_raise_passes_when_the_model_path_is_relative(monkeypatch):
    """Regression (CI fuzz seed 100051): a relative path made the model's own raise look like an interpreter error."""
    monkeypatch.chdir(ROOT)
    model = load_model(Path("models/user_throw.py"))
    result = check(model, is_strict_throws=False, should_check_deadlock=False, max_states=10_000)
    assert result.outcome is Outcome.PASSED


def test_an_error_on_the_line_of_a_raise_is_not_the_one_raised(tmp_path):
    path = tmp_path / "raises.py"
    path.write_text("def check(wrong: bool) -> None:\n    if wrong:\n        raise ValueError([][3])\n")
    assert run(path).outcome is Outcome.EXCEPTION

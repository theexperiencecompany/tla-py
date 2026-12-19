"""Plain TLA+ specs checked by the real TLC: from the command line with TLC's exit codes, and through check()."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tla_py import CheckStatus, ModelConfig, SpecError, check, parse_config

SPECS = Path(__file__).parent / "specs"
TLA_PY = str(Path(sys.executable).parent / "tla-py")


def run_cli(*arguments: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run([TLA_PY, *arguments], cwd=cwd, capture_output=True, text=True, check=False)


@pytest.fixture
def specs(tmp_path: Path) -> Path:
    """A copy of the fixtures, so TLC's states/ and trace files land in a scratch folder."""
    shutil.copytree(SPECS, tmp_path, dirs_exist_ok=True)
    return tmp_path


@pytest.mark.parametrize("name", ["Counter.tla", "Counter", "Counter.cfg"])
def test_a_passing_spec_exits_0_with_tlcs_own_output(specs: Path, name: str):
    run = run_cli(name, cwd=specs)
    assert run.returncode == 0, run.stdout
    assert "Model checking completed. No error has been found." in run.stdout
    assert "4 states generated, 3 distinct states found, 0 states left on queue." in run.stdout


def test_an_invariant_violation_exits_12_with_the_trace(specs: Path):
    run = run_cli("Counter.tla", "-config", "Four.cfg", "-noGenerateSpecTE", cwd=specs)
    assert run.returncode == 12
    assert "Error: Invariant Small is violated." in run.stdout
    assert "count = 3" in run.stdout


def test_a_deadlock_exits_11_unless_deadlock_checking_is_off(specs: Path):
    assert run_cli("Stop.tla", "-noTE", cwd=specs).returncode == 11
    assert run_cli("Stop.tla", "-deadlock", cwd=specs).returncode == 0


def test_a_liveness_violation_exits_13(specs: Path):
    run = run_cli("Stop.tla", "-config", "Liveness.cfg", "-noTE", cwd=specs)
    assert run.returncode == 13
    assert "Temporal property ReachesFive was violated" in run.stdout


def test_a_missing_config_exits_151(specs: Path):
    (specs / "Stop.cfg").unlink()
    assert run_cli("Stop.tla", cwd=specs).returncode == 151


def test_tlc_options_pass_through_to_a_simulation(specs: Path):
    run = run_cli("Counter.tla", "-simulate", "num=3", "-depth", "5", "-seed", "1", "-workers", "1", cwd=specs)
    assert run.returncode == 0, run.stdout
    assert "Simulation using seed 1" in run.stdout
    assert "3 traces generated" in run.stdout


def test_several_files_print_a_header_each_and_exit_with_the_first_failure(specs: Path):
    run = run_cli("Counter.tla", "Stop.tla", "S*.tla", "-noTE", cwd=specs)
    headers = [line for line in run.stdout.splitlines() if line.startswith("Checking ") and " with " in line]
    assert headers == ["Checking Counter.tla with Counter.cfg", *["Checking Stop.tla with Stop.cfg"] * 2]
    assert run.returncode == 11


def test_check_returns_the_verdict_counts_and_trace():
    result = check(SPECS / "Counter.tla", parse_config((SPECS / "Four.cfg").read_text()))
    assert result.status is CheckStatus.INVARIANT_VIOLATION
    assert result.violation is not None
    assert result.violation.name == "Small"
    assert [step.action for step in result.violation.trace] == [None, "Increment", "Increment", "Increment"]
    assert [step.state["count"] for step in result.violation.trace] == [0, 1, 2, 3]
    assert (result.generated_states, result.distinct_states, result.depth) == (4, 4, 4)
    assert result.exit_code == 12


def test_check_takes_module_text_and_a_changed_config():
    config = parse_config((SPECS / "Counter.cfg").read_text())
    assert check((SPECS / "Counter.tla").read_text(), config).status is CheckStatus.SUCCESS
    config.constants["Limit"] = 5
    assert check((SPECS / "Counter.tla").read_text(), config.to_text()).status is CheckStatus.INVARIANT_VIOLATION


def test_check_reports_deadlock_and_liveness_with_the_cycle():
    assert check(SPECS / "Stop.tla").status is CheckStatus.DEADLOCK
    result = check(SPECS / "Stop.tla", (SPECS / "Liveness.cfg").read_text())
    assert result.status is CheckStatus.LIVENESS_VIOLATION
    assert result.violation is not None
    assert result.violation.name == "ReachesFive"
    assert result.violation.loop_start is not None
    assert result.violation.trace[-1].state["count"] == 2


def test_check_fails_loud_on_a_spec_tlc_cannot_parse():
    with pytest.raises(SpecError, match="could not read the spec"):
        check("---- MODULE Broken ----\nInit == \n====\n", ModelConfig(init="Init", next="Init"))

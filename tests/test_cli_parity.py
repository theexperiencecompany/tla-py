"""A Python model takes TLC's options, prints its frame, and checks alongside TLA+ specs in one run."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent
EXAMPLES = ROOT.parent / "examples"
TLA_PY = str(Path(sys.executable).parent / "tla-py")


def run_cli(*arguments: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run([TLA_PY, *arguments], cwd=cwd, capture_output=True, text=True, check=False)


def test_frame_prints_variables_actions_with_domains_and_rules_before_the_check():
    run = run_cli(str(EXAMPLES / "bank.py"), "--frame")
    frame = run.stdout[run.stdout.index("---- MODULE Frame ----") : run.stdout.index("CHECK_DEADLOCK")]
    assert "VARIABLES balances" in frame
    assert "/\\ balances = [alice |-> 2, bob |-> 2]" in frame
    assert (
        '\\E source \\in {"alice", "bob"}, target \\in {"alice", "bob"}, amount \\in {-3, -2, -1, 0, 1, 2, 3} '
        ": transfer(source, target, amount)"
    ) in frame
    assert "INVARIANTS\n  no_overdraft" in frame
    assert run.stdout.index("CHECK_DEADLOCK FALSE") < run.stdout.index("Checking bank.py")
    assert run.returncode == 12


def test_no_frame_without_the_flag():
    assert "MODULE Frame" not in run_cli(str(EXAMPLES / "counter.py")).stdout


def test_workers_keep_the_cross_checked_verdict():
    run = run_cli(str(EXAMPLES / "deposit.py"), "-workers", "2", "-seed", "3")
    assert run.returncode == 12, run.stdout
    assert "Error: Invariant counts_every_deposit is violated." in run.stdout
    assert "disagrees" not in run.stdout


def test_a_simulation_finds_the_bug_replays_it_and_says_it_was_not_cross_checked():
    run = run_cli(str(EXAMPLES / "counter.py"), "-simulate", "num=20", "-depth", "10", "-seed", "1")
    assert run.returncode == 12, run.stdout
    assert "Not cross-checked: a simulation samples behaviours" in run.stdout
    assert "Error: Invariant small is violated." in run.stdout


def test_a_passing_simulation_is_not_called_a_proof(tmp_path: Path):
    model = tmp_path / "bounded.py"
    model.write_text("count = 0\n\n\ndef increment() -> None:\n    global count\n    count = (count + 1) % 3\n")
    run = run_cli(str(model), "-simulate", "num=5", "-depth", "10")
    assert run.returncode == 0, run.stdout
    assert "Simulation found no error. It samples behaviours at random, so this is not a proof." in run.stdout


def test_an_option_about_the_generated_tla_is_refused():
    run = run_cli(str(EXAMPLES / "counter.py"), "-inv", "TRUE")
    assert run.returncode == 1
    assert "-inv doesn't apply to a Python model" in run.stdout


def test_python_models_and_specs_check_in_one_run_with_the_first_failing_code(tmp_path: Path):
    shutil.copytree(ROOT / "specs", tmp_path, dirs_exist_ok=True)
    run = run_cli("Counter.tla", str(EXAMPLES / "counter.py"), "Stop.tla", "-noTE", cwd=tmp_path)
    assert "Checking Counter.tla with Counter.cfg" in run.stdout
    assert f"Checking {EXAMPLES / 'counter.py'}" in run.stdout
    assert "Checking Stop.tla with Stop.cfg" in run.stdout
    assert run.returncode == 12


@pytest.mark.parametrize(("flag", "code"), [("--check-deadlock", 11), ("-deadlock", 0)])
def test_deadlock_flags_on_a_python_model(flag: str, code: int):
    assert run_cli(str(ROOT / "models" / "stuck.py"), flag).returncode == code

"""--engine manyan checks the same translation with Manyan: no Java, the same verdicts, the same traces."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tla_py import manyan_run, tlc_cache
from tla_py.manyan_run import ManyanLaunchError, find_manyan
from tla_py.model import load_model
from tla_py.release_cache import CACHE_ENVIRONMENT_VARIABLE
from tla_py.tlc import run_tlc
from tla_py.tlc_options import ModelTlcSettings
from tla_py.translate import translate
from tla_py.verdict import Outcome

try:
    find_manyan()
except ManyanLaunchError:
    pytest.skip("manyan is not installed (pip install manyan)", allow_module_level=True)

ROOT = Path(__file__).parents[1]
EXAMPLES = ROOT / "examples"
MODELS = ROOT / "tests" / "models"
TLA_PY = str(Path(sys.executable).parent / "tla-py")
SETTINGS = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 10_000}
COUNTS = re.compile(r"^([\d,]+) states generated, ([\d,]+) distinct states found", re.MULTILINE)


@pytest.fixture(autouse=True)
def no_java(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty cache, and no java on PATH: none of these checks may need one."""
    monkeypatch.setenv(CACHE_ENVIRONMENT_VARIABLE, str(tmp_path / "cache"))
    monkeypatch.delenv(tlc_cache.CACHE_ENVIRONMENT_VARIABLE, raising=False)
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent) + os.pathsep + "/nonexistent")


def run_cli(model: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    environment = {**os.environ}
    return subprocess.run(
        [TLA_PY, str(model), *arguments], capture_output=True, text=True, check=False, env=environment, timeout=300
    )


def counts(output: str) -> tuple[str, str]:
    match = COUNTS.search(output)
    assert match, output
    return match.group(1), match.group(2)


@pytest.mark.parametrize(
    "model",
    [
        MODELS / "objects" / "dunders.py",
        MODELS / "semantics" / "conditional_effects.py",
        MODELS / "semantics" / "generators.py",
        MODELS / "semantics" / "strings.py",
        MODELS / "semantics" / "unpacking.py",
    ],
)
def test_manyan_finishes_models_that_use_string_methods_generators_and_dunders(model: Path):
    manyan = run_cli(model, "--engine", "manyan")
    python = run_cli(model, "--engine", "python")
    assert manyan.returncode == python.returncode, manyan.stdout
    assert "disagrees" not in manyan.stdout


@pytest.mark.parametrize(
    ("model", "code", "message"),
    [
        (EXAMPLES / "bank.py", 12, "Error: Invariant no_overdraft is violated."),
        (EXAMPLES / "deposit.py", 12, "Error: Invariant counts_every_deposit is violated."),
        (MODELS / "objects" / "pydantic_orders.py", 12, "Error: Invariant ship_bounded is violated."),
        (MODELS / "bank_fixed.py", 0, "Model checking completed. No error has been found."),
        (MODELS / "properties" / "async_lock.py", 0, "Model checking completed. No error has been found."),
    ],
)
def test_manyan_gives_the_verdict_of_the_python_engine_with_the_same_counts(model: Path, code: int, message: str):
    manyan = run_cli(model, "--engine", "manyan")
    python = run_cli(model, "--engine", "python")
    assert manyan.returncode == code, manyan.stdout
    assert message in manyan.stdout
    assert "disagrees" not in manyan.stdout
    assert python.returncode == code
    if code == 0:
        assert counts(manyan.stdout)[1] == counts(python.stdout)[1]


def test_manyan_prints_the_shortest_trace_as_python_calls():
    run = run_cli(EXAMPLES / "bank.py", "--engine", "manyan")
    assert "State 2: <transfer('bob', 'alice', -3)>" in run.stdout
    assert "balances = {'alice': -1, 'bob': 5}" in run.stdout


def test_workers_pass_to_manyan_and_keep_the_verdict():
    run = run_cli(EXAMPLES / "deposit.py", "--engine", "manyan", "-workers", "2")
    assert run.returncode == 12, run.stdout
    assert "disagrees" not in run.stdout


def test_a_tlc_option_manyan_lacks_is_refused_before_anything_runs():
    run = run_cli(EXAMPLES / "bank.py", "--engine", "manyan", "-simulate", "-depth", "10")
    assert run.returncode == 1
    assert "Manyan takes only -workers and -deadlock" in run.stdout


def test_without_java_the_default_engine_is_manyan(tmp_path: Path):
    run = run_cli(EXAMPLES / "bank.py", "--emit-tla", str(tmp_path))
    assert run.returncode == 12, run.stdout
    assert "manyan version" in (tmp_path / "tlc-output.txt").read_text()
    assert "Invariant no_overdraft is violated" in run.stdout


def test_without_java_an_option_only_tlc_takes_still_asks_for_tlc():
    run = run_cli(EXAMPLES / "bank.py", "-simulate", "-depth", "10")
    assert run.returncode == 5
    assert "couldn't run TLC" in run.stdout


def test_ordinals_of_the_first_characters_are_right_including_nul(tmp_path: Path):
    model = tmp_path / "ords.py"
    model.write_text(
        'code = 0\n\n\ndef step() -> None:\n    global code\n    code = ord("\\x00") + ord("\\x01") + ord("\\t")\n\n\n'
        "def right() -> bool:\n    return code in (0, 10)\n"
    )
    run = run_cli(model, "--engine", "manyan")
    assert run.returncode == 0, run.stdout


@pytest.fixture
def searches(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """The directories Manyan really searched, one per run."""
    started: list[Path] = []
    search = manyan_run.search

    def recording(manyan: str, directory: Path, settings: ModelTlcSettings) -> tuple[str, dict[str, float]]:
        started.append(directory)
        return search(manyan, directory, settings)

    monkeypatch.setattr(manyan_run, "search", recording)
    return started


def test_an_unchanged_translation_is_read_from_the_cache_not_rerun(searches: list[Path], tmp_path: Path):
    model = load_model(EXAMPLES / "deposit.py")
    spec = translate(model, **SETTINGS)
    first = run_tlc(model, spec, is_strict_throws=False, workdir=tmp_path / "one", checker="manyan")
    again = run_tlc(model, spec, is_strict_throws=False, workdir=tmp_path / "two", checker="manyan")
    assert len(searches) == 1
    assert again.result == first.result
    assert first.result.outcome is Outcome.INVARIANT


def test_a_missing_manyan_says_how_to_install_it(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(manyan_run.MANYAN_ENVIRONMENT_VARIABLE, "/nonexistent/manyan")
    with pytest.raises(ManyanLaunchError, match="not a file"):
        find_manyan()
    monkeypatch.delenv(manyan_run.MANYAN_ENVIRONMENT_VARIABLE)
    monkeypatch.setattr(sys, "executable", "/nonexistent/bin/python")
    monkeypatch.setenv("PATH", "/nonexistent")
    with pytest.raises(ManyanLaunchError, match="pip install"):
        find_manyan()


def test_a_relative_manyan_path_is_made_absolute_for_the_run_in_the_model_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "manyan").write_text("")
    monkeypatch.setenv(manyan_run.MANYAN_ENVIRONMENT_VARIABLE, "bin/manyan")
    assert find_manyan() == str((tmp_path / "bin" / "manyan").resolve())


def test_a_manyan_that_cannot_be_executed_is_a_launch_error_not_a_crash(tmp_path: Path):
    plain = tmp_path / "manyan"
    plain.write_text("not a program")
    with pytest.raises(ManyanLaunchError, match="did not start"):
        manyan_run.manyan_version(str(plain))

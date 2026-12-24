"""Coverage diagnostics for Python models checked from the CLI."""

from pathlib import Path

import pytest

from tla_py import tlc_cache, tlc_run
from tla_py.cli import main
from tla_py.release_cache import ReleaseError


def run_model(tmp_path: Path, source: str, *options: str) -> int:
    model = tmp_path / "model.py"
    model.write_text(source)
    with pytest.raises(SystemExit) as exit_info:
        main([str(model), *options])
    code = exit_info.value.code
    assert isinstance(code, int)
    return code


@pytest.mark.parametrize("engine", ["tlc", "python"])
def test_a_file_with_nothing_to_check_is_not_a_success(tmp_path, capsys, engine):
    assert run_model(tmp_path, "count = 0\n", "--engine", engine) == 3
    output = capsys.readouterr().out
    assert "no actions or rules" in output
    assert "No error has been found" not in output


@pytest.mark.parametrize(
    ("engine", "code", "message"),
    [
        ("tlc", 3, "tla-py checks classes by running the Python directly"),
        ("python", 12, "AttributeError: 'Counter' object has no attribute 'count'"),
    ],
)
def test_class_only_model_is_not_a_success(tmp_path, capsys, engine, code, message):
    source = "class Counter:\n    def increment(self):\n        self.count += 1\n"
    assert run_model(tmp_path, source, "--engine", engine) == code
    output = capsys.readouterr().out
    assert message in output
    assert "No error has been found" not in output


def test_initial_state_rule_still_finds_a_violation(tmp_path):
    assert run_model(tmp_path, "def valid():\n    return False\n", "--engine", "python") == 12


def test_explicit_deadlock_check_needs_no_action(tmp_path):
    assert run_model(tmp_path, "count = 0\n", "--engine", "python", "--check-deadlock") == 11


def test_action_without_an_invariant_can_still_check_for_errors(tmp_path):
    assert run_model(tmp_path, "n = 0\ndef reset():\n    global n\n    n = 0\n", "--engine", "python") == 0


@pytest.mark.parametrize("options", [(), ("--no-cross-check",)])
def test_only_a_cross_checked_tlc_run_reports_the_python_coverage(tmp_path, capsys, options):
    source = """\
count = 0

def increment():
    global count
    if count > 0:
        count += 1

def bounded():
    return count <= 1
"""
    assert run_model(tmp_path, source, *options) == 0
    output = capsys.readouterr().out
    assert ("went unchecked: increment" in output) == (not options)


@pytest.mark.parametrize(("options", "code"), [((), 0), (("--engine", "tlc"), 5)])
def test_without_tlc_the_python_is_run_unless_tlc_was_asked_for(tmp_path, capsys, monkeypatch, options, code):
    def fail() -> Path:
        raise ReleaseError("couldn't download it")

    monkeypatch.setattr(tlc_cache, "find_jar", fail)
    monkeypatch.setattr(tlc_run, "find_jar", fail)
    source = (
        "n = 0\n\ndef up() -> None:\n    global n\n    n = min(n + 1, 2)\n\ndef small() -> bool:\n    return n <= 2\n"
    )
    assert run_model(tmp_path, source, *options) == code
    out = capsys.readouterr().out
    assert "couldn't run TLC: couldn't download it" in out
    assert ("No error has been found" in out) == (code == 0)

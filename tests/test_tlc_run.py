"""The raced TLC search answers with the single worker unless the parallel run passes first."""

from pathlib import Path

import pytest

from tla_py import tlc_run

PASS = tlc_run.PASSED_LINE
VIOLATION = "Error: Invariant Inv_x is violated."


def fake_tlc(monkeypatch: pytest.MonkeyPatch, single: tuple[float, str], parallel: tuple[float, str]) -> None:
    """Make the one-worker and parallel TLC runs print a line after a delay."""
    runs = {1: single}

    def command(_java: str, _directory: Path, workers: int, _options: tuple[str, ...] = ()) -> list[str]:
        delay, line = runs.get(workers, parallel)
        return ["/bin/sh", "-c", f"echo 'TLC2 Version fake'; sleep {delay}; echo '{line}'"]

    monkeypatch.setattr(tlc_run, "_command", command)
    monkeypatch.setattr(tlc_run, "RACE_AFTER_SECONDS", 0.0)
    monkeypatch.setenv(tlc_run.WORKERS_ENVIRONMENT_VARIABLE, "4")


def test_a_parallel_pass_that_finishes_first_is_the_answer(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    fake_tlc(monkeypatch, single=(5, VIOLATION), parallel=(0.1, PASS))
    output, _phases = tlc_run.search("java", tmp_path)
    assert PASS in output


def test_a_parallel_violation_waits_for_the_single_worker(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    fake_tlc(monkeypatch, single=(0.5, "Error: Invariant Inv_y is violated."), parallel=(0.1, VIOLATION))
    output, _phases = tlc_run.search("java", tmp_path)
    assert "Inv_y" in output


def test_a_single_worker_that_finishes_first_is_the_answer(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    fake_tlc(monkeypatch, single=(0.1, VIOLATION), parallel=(5, PASS))
    output, _phases = tlc_run.search("java", tmp_path)
    assert VIOLATION in output


def test_a_quick_model_never_starts_the_parallel_run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    fake_tlc(monkeypatch, single=(0, PASS), parallel=(0, "never"))
    monkeypatch.setattr(tlc_run, "RACE_AFTER_SECONDS", 5.0)
    started: list[int] = []
    command = tlc_run._command

    def recording(java: str, directory: Path, workers: int, options: tuple[str, ...] = ()) -> list[str]:
        started.append(workers)
        return command(java, directory, workers, options)

    monkeypatch.setattr(tlc_run, "_command", recording)
    output, _phases = tlc_run.search("java", tmp_path)
    assert PASS in output
    assert started == [1]

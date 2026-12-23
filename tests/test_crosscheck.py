"""The cross-check compares what each state holds, not only how many states each engine reached."""

from pathlib import Path

import pytest

from tla_py import tlc, tlc_run
from tla_py.checker import check
from tla_py.crosscheck import find_differences
from tla_py.model import load_model
from tla_py.tlc import run_tlc
from tla_py.translate import translate
from tla_py.verdict import Outcome, Result

SETTINGS = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 10_000}
SOURCE = """
flag = False

def turn_on() -> None:
    global flag
    flag = True
"""


def test_the_same_number_of_different_states_is_a_disagreement(tmp_path: Path):
    path = tmp_path / "flag.py"
    path.write_text(SOURCE)
    model = load_model(path)
    direct = check(model, **SETTINGS)
    wrong = Result(Outcome.PASSED, distinct=2, states=[{"flag": False}, {"flag": 1}])
    assert find_differences(model, direct, wrong) == ["TLC reached a state the Python never does: flag = 1"]
    fewer = Result(Outcome.PASSED, distinct=2, states=[{"flag": False}, {"flag": False}])
    assert find_differences(model, direct, fewer) == ["the Python reaches a state TLC never does: flag = True"]


@pytest.mark.parametrize("checker", ["tlc", "manyan"])
def test_a_cached_run_still_compares_its_states(tmp_path: Path, monkeypatch, checker: str):
    monkeypatch.setenv("TLA_PY_CACHE_DIR", str(tmp_path / "cache"))
    path = tmp_path / "flag.py"
    path.write_text(SOURCE)
    model = load_model(path)
    spec = translate(model, **SETTINGS)
    for attempt in ("fresh", "cached"):
        run = run_tlc(model, spec, is_strict_throws=False, workdir=tmp_path / attempt, checker=checker)
        assert [state["flag"] for state in run.result.states] == [False, True]


@pytest.mark.parametrize("ending", ["\n", "\r\n"])
def test_a_dump_reads_the_same_with_either_line_ending(tmp_path: Path, monkeypatch, ending: str):
    monkeypatch.setattr(tlc, "MAX_COMPARED_STATES", 2)
    dump = tmp_path / tlc_run.REACHED_FILE
    dump.write_bytes("".join(f"State {n}:{ending}x = {n}{ending}{ending}" for n in (1, 2, 3)).encode())
    assert tlc._dumped(dump) == "State 1:\nx = 1\n\nState 2:\nx = 2\n\n"

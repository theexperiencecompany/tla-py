"""The stage runs a test on a loop, a clock and stand-ins of its own, where nothing waits for what can't come."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tla_py.rehearsal import Rehearsed, tell
from tla_py.stand_ins import StandInFinder

WAITS = """
import threading
from tla_py.stage import Stage, StuckError, on_stage

with on_stage(Stage(set(), "")):
    print("in time:", threading.Event().wait(timeout=600))
    try:
        threading.Event().wait()
    except StuckError as error:
        print(error)
"""


def test_a_wait_for_a_thread_that_was_never_started_ends_at_once():
    """Outside a check of its own, as another test may have left a thread running."""
    ended = subprocess.run([sys.executable, "-c", WAITS], capture_output=True, text=True, timeout=60)  # noqa: S603
    assert ended.stdout.splitlines() == [
        "in time: False",
        "the test waits for another thread, and tla-py starts none",
    ]


def test_the_tests_files_are_found_by_a_whole_dotted_name_too(tmp_path: Path):
    """As pytest's importlib mode asks for them, in the folder their packages start in."""
    file = tmp_path / "tests" / "test_it.py"
    file.parent.mkdir()
    file.write_text("async def answer():\n    return 1\n")
    finder = StandInFinder([file.parent], [])
    found = finder.find_spec("tests.test_it", [str(tmp_path)])
    assert found is not None and found.origin == str(file)
    assert finder.files == {str(file)}


@pytest.mark.parametrize("limit", ["PART_SECONDS", "PART_WAIT_SECONDS"])
def test_looking_for_calls_ends_when_its_time_is_up(tmp_path: Path, limit: str):
    (tmp_path / "gate.py").write_text("class Gate:\n    async def run(self):\n        return 1\n")
    run = "def test_{0}():\n    asyncio.run(Gate().run())\n"
    (tmp_path / "test_gate.py").write_text("import asyncio\nfrom gate import Gate\n" + run.format(1) + run.format(2))
    files, tests = [str(tmp_path / "gate.py")], [str(tmp_path / "test_gate.py")]
    task = json.dumps({"files": files, "tests": tests, "only_class": "", "schedule": ""})

    def found(first: str) -> dict[str, int]:
        program = f"import sys; from tla_py import rerun; {first}; rerun.main(*sys.argv[1:])"
        told = tmp_path / "told.json"
        subprocess.run([sys.executable, "-c", program, task, str(told)], cwd=tmp_path, check=True, timeout=60)  # noqa: S603
        return json.loads(told.read_text())

    assert found("pass")["pairs_tried"] == 1
    late = found(f"rerun.{limit} = -1")
    assert (late["pairs"], late["tests_left"]) == (0, 2)


def test_what_there_was_no_time_for_is_said(capsys):
    tell(Rehearsed((), pairs=3, pairs_tried=2, runs=1200, tests_left=4, tests_broken=0, runs_broken=0), is_replay=False)
    assert "(2 of 3 pairs, 1,200 runs; no time for 4 of the tests): nothing to report." in capsys.readouterr().out

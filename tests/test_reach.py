"""The reach score counts a line only when a call tla-py makes runs it, never because a test did."""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
# Only a test says what title() takes. No copy of a generator can be kept, so tla-py never calls held().
CODE = """
import types


def pause(times: int):
    # Long enough for a thread the tests left to run meanwhile.
    return sum(range(5_000_000)) * times


def title(book: types.SimpleNamespace):
    return book.name.title()


def held(gate: types.GeneratorType):
    first = next(gate)
    return first
"""
TESTS = """
import threading
from types import SimpleNamespace

from tiny.code import held, title

def test_title():
    assert title(SimpleNamespace(name="dune")) == "Dune"

def test_held():
    assert held(letter for letter in "ab") == "a"

def test_left_running():
    def keep_calling():
        while True:
            held(letter for letter in "ab")

    threading.Thread(target=keep_calling, daemon=True).start()
"""


def test_lines_the_tests_run_count_nothing_and_what_they_pass_counts(tmp_path: Path):
    installed = tmp_path / "site"
    (installed / "tiny").mkdir(parents=True)
    (installed / "tiny" / "__init__.py").write_text("")
    (installed / "tiny" / "code.py").write_text(CODE)
    (installed / "tiny-1.0.dist-info").mkdir()
    (installed / "tiny-1.0.dist-info" / "METADATA").write_text("Name: tiny\nVersion: 1.0\n")
    (installed / "tiny-1.0.dist-info" / "RECORD").write_text("tiny/__init__.py,,\ntiny/code.py,,\n")
    # A tests package with a conftest, as this repository's own is: the two must not be taken for each other.
    (tmp_path / "tests" / "tree" / "tests").mkdir(parents=True)
    (tmp_path / "tests" / "tree" / "tests" / "__init__.py").write_text("")
    (tmp_path / "tests" / "tree" / "tests" / "conftest.py").write_text("")
    (tmp_path / "tests" / "tree" / "tests" / "test_code.py").write_text(TESTS)
    (tmp_path / "tests" / "source.json").write_text(json.dumps({"paths": ["tests"]}))

    def score(*tests: str) -> dict[str, object]:
        command = [sys.executable, "-m", "tests.reach.measure", "tiny", *tests]
        path = f"{ROOT / 'src'}:{ROOT}:{installed}"
        ended = subprocess.run(  # noqa: S603
            command, env={"PYTHONPATH": path}, capture_output=True, text=True, timeout=60, check=True
        )
        return json.loads(ended.stdout.splitlines()[-1])

    without, with_tests = score(), score(str(tmp_path / "tests"))
    assert without["counts"]["lines"] == with_tests["counts"]["lines"] == 4
    assert with_tests["tests"]["ran"] == 3
    assert with_tests["tests"]["threads"] == 1
    # pause() either way, title() with the test's book; held()'s two lines ran only in the tests.
    assert without["counts"]["lines run"] == 1
    assert with_tests["counts"]["lines run"] == 2

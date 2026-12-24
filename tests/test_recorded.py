"""Inputs come from the project's own tests: what they called the code with, and the objects they made."""

import subprocess
import sys
from pathlib import Path

import pytest

SHELF = """
class Shelf:
    def __init__(self, books, size):
        if size < len(books):
            raise ValueError("too small")
        self.books = books
        self.size = size

    def newest(self):
        return self.books[-1].upper()

    def take(self):
        if self.books:
            self.books.pop()
"""
SHELF_TESTS = """
import pytest
from shelf import Shelf

def test_newest():
    assert Shelf(["dune"], 3).newest() == "DUNE"

def test_too_small():
    with pytest.raises(ValueError):
        Shelf(["a", "b"], 1)
"""


@pytest.fixture
def project(tmp_path: Path):
    """Write files, run tla-py on them in a process of its own, as pytest can't run inside pytest."""

    def run(files: dict[str, str], *arguments: str) -> tuple[int, str]:
        for name, text in files.items():
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        command = [sys.executable, "-c", "from tla_py.cli import main; main()", *arguments]
        ended = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, timeout=60)  # noqa: S603
        return ended.returncode, ended.stdout + ended.stderr

    return run


def test_a_class_no_hint_describes_is_checked_from_the_objects_its_tests_made(project):
    files = {"shelf.py": SHELF, "tests/test_shelf.py": SHELF_TESTS}
    assert "IndexError" not in project(files, "shelf.py")[1]
    code, out = project(files, "shelf.py", "--tests", "tests")
    assert "Ran 2 tests to see" in out
    assert "starts from 1 objects its tests made" in out
    assert "IndexError: list index out of range" in out
    assert "<Shelf.take()>" in out
    assert code == 12


def test_a_function_gets_the_values_its_tests_pass_and_mixes_them(project):
    code = "def initials(row, size):\n    return row['name'].split()[size - 1][0]\n"
    tests = (
        "from names import initials\n"
        "def test_two():\n    assert initials({'name': 'Ada Lovelace'}, 2) == 'L'\n"
        "def test_one():\n    assert initials({'name': 'Plato'}, 1) == 'P'\n"
    )
    ended, out = project({"names.py": code, "test_names.py": tests}, "names.py", "--tests", "test_names.py")
    assert "after initials({'name': 'Plato'}, 2)" in out
    assert "if row takes what the tests give it" in out
    # Each value came from a test, but no test passed the two together: that is a guess, so no verdict.
    assert ended == 3

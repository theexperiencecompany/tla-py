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
    assert "after Shelf.take(), then Shelf.newest()" in out
    # Nobody wrote a rule, so there is no verdict.
    assert code == 3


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


def test_a_rule_someone_wrote_still_decides_the_verdict(project):
    rule = "\n    @tla.invariant\n    def is_never_empty(self) -> bool:\n        return bool(self.books)\n"
    files = {"shelf.py": "import tla_py as tla\n" + SHELF + rule, "tests/test_shelf.py": SHELF_TESTS}
    code, out = project(files, "shelf.py", "--tests", "tests")
    assert "Error: Invariant Shelf.is_never_empty is violated." in out
    assert code == 12


def test_only_the_calls_that_reach_outside_are_left_out(project):
    code = "def save(text, path=None):\n    if path:\n        open(path, 'w').write(text)\n    return text[0]\n"
    tests = (
        "from store import save\n"
        "def test_kept():\n    assert save('a') == 'a'\n"
        "def test_written(tmp_path):\n    assert save('b', tmp_path / 'x') == 'b'\n"
    )
    _, out = project({"store.py": code, "test_store.py": tests}, "store.py", "--tests", "test_store.py")
    assert "without 2 of its argument lists: it writes a file" in out
    assert "called 1 of store.py" in out
    # What is left is still varied: an empty text.
    assert "after save('', None)" in out


def test_the_tests_leave_no_trace_in_the_code_under_check(project):
    code = "names = []\n\ndef add(name):\n    names.append(name)\n\ndef few() -> bool:\n    return len(names) < 4\n"
    tests = (
        "import book\ndef test_add():\n    for n in range(9):\n        book.add('ab'[n % 2])\n    assert book.names\n"
    )
    _, out = project({"book.py": code, "test_book.py": tests}, "book.py", "--tests", "test_book.py")
    assert "Invariant few is violated" in out
    assert "after add('a'), then add('a'), then add('a'), then add('a')" in out


def test_tests_that_do_not_run_are_an_error_and_not_a_pass(project):
    code, out = project(
        {"shelf.py": SHELF, "test_shelf.py": "import missing_library\n"}, "shelf.py", "--tests", "test_shelf.py"
    )
    assert code == 1
    assert "no test ran" in out
    assert "missing_library" in out


def test_a_small_change_to_what_a_test_passes_finds_the_crash(project):
    code = (
        "def channels(color):\n"
        "    if not color.startswith('rgb(') or not color.endswith(')'):\n        raise ValueError(color)\n"
        "    first, *rest = [part for part in color[4:-1].split(',') if part]\n"
        "    return [int(first), len(rest)]\n"
    )
    tests = "from color import channels\ndef test_it():\n    assert channels('rgb(1, 2, 3)') == [1, 2]\n"
    ended, out = project({"color.py": code, "test_color.py": tests}, "color.py", "--tests", "test_color.py")
    assert "not enough values to unpack" in out
    assert "after channels('rgb(" in out
    assert ended == 3


def test_a_constant_that_turns_out_to_change_is_not_passed_over_in_silence(project):
    code = (
        "prices = {'tea': 3}\n\nclass Till:\n    def __init__(self):\n        self.open = True\n\n"
        "    def raise_all(self):\n        for name in prices:\n            prices[name] += 1\n\n"
        "    def cheap(self):\n        return [n for n in range(6)][prices['tea']]\n"
    )
    tests = (
        "from till import Till\ndef test_it():\n    till = Till()\n    till.raise_all()\n    assert till.cheap() == 4\n"
    )
    _, out = project({"till.py": code, "test_till.py": tests}, "till.py", "--tests", "test_till.py")
    assert "after Till.raise_all(), then Till.raise_all(), then Till.raise_all(), then Till.cheap()" in out


def test_an_object_whose_copy_never_ends_costs_only_itself(project):
    code = (
        "class Endless:\n    def __deepcopy__(self, memo):\n        while True:\n            pass\n\n"
        "def size(thing, count):\n    return [1, 2][count]\n"
    )
    tests = "from sizes import Endless, size\ndef test_it():\n    size(Endless(), 0)\n    assert size('a', 1) == 2\n"
    _, out = project({"sizes.py": code, "test_sizes.py": tests}, "sizes.py", "--tests", "test_sizes.py")
    assert "IndexError: list index out of range" in out


def test_a_project_that_is_a_pytest_plugin_itself_is_recorded_too(project):
    files = {
        "twice.py": "def double(x: int):\n    return x * 2\n",
        "conftest.py": 'pytest_plugins = ["twice"]\n',
        "pytest.ini": "[pytest]\nfilterwarnings = error\n",
        "test_twice.py": "from twice import double\ndef test_double():\n    assert double(2) == 4\n",
    }
    _, out = project(files, "twice.py", "--tests", "test_twice.py")
    assert "Ran 1 tests to see" in out

"""Inputs come from the project's own tests: what they called the code with, and the objects they made."""

import sys
import time

import pytest

from tla_py.guard import silent
from tla_py.varied import _pairs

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


def test_a_function_gets_what_its_tests_pass_with_small_changes_of_the_same_types(project):
    code = "def initials(row, size):\n    return row['name'].split()[size - 1][0]\n"
    tests = (
        "from names import initials\n"
        "def test_two():\n    assert initials({'name': 'Ada Lovelace'}, 2) == 'L'\n"
        "def test_one():\n    assert initials({'name': 'Plato'}, 1) == 'P'\n"
    )
    ended, out = project({"names.py": code, "test_names.py": tests}, "names.py", "--tests", "test_names.py")
    assert "IndexError: list index out of range at names.py:2" in out
    assert "TypeError" not in out
    # No test made that call, and no rule forbids the crash: no verdict.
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
    assert "calls like the ones its tests make: it writes a file" in out
    assert "called 1 of store.py" in out
    # What is left is still varied: an empty text.
    assert "after save('', None)" in out


def test_the_tests_leave_no_trace_in_the_code_under_check(project):
    code = (
        "import tla_py as tla\n\nnames = []\n\ndef add(name):\n    names.append(name)\n\n"
        "@tla.invariant\ndef few() -> bool:\n    return len(names) < 4\n"
    )
    tests = (
        "import book\ndef test_add():\n    for n in range(9):\n        book.add('ab'[n % 2])\n    assert book.names\n"
    )
    ended, out = project({"book.py": code, "test_book.py": tests}, "book.py", "--tests", "test_book.py")
    assert "Invariant few is violated" in out
    assert out.count("<add('a')>") == 4
    assert ended == 12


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
        "def size(thing, count):\n    return 6 // count\n"
    )
    tests = "from sizes import Endless, size\ndef test_it():\n    size(Endless(), 3)\n    assert size('a', 2) == 3\n"
    _, out = project({"sizes.py": code, "test_sizes.py": tests}, "sizes.py", "--tests", "test_sizes.py")
    assert "ZeroDivisionError" in out


def test_a_project_that_is_a_pytest_plugin_itself_is_recorded_too(project):
    files = {
        "twice.py": "def double(x: int):\n    return x * 2\n",
        "conftest.py": 'pytest_plugins = ["twice"]\n',
        "pytest.ini": "[pytest]\nfilterwarnings = error\n",
        "test_twice.py": "from twice import double\ndef test_double():\n    assert double(2) == 4\n",
    }
    _, out = project(files, "twice.py", "--tests", "test_twice.py")
    assert "Ran 1 tests to see" in out


def test_a_project_whose_pytest_options_name_the_cache_is_recorded_too(project):
    files = {
        "twice.py": "def double(x: int):\n    return x * 2\n",
        "pytest.ini": "[pytest]\naddopts = --cache-clear\n",
        "test_twice.py": "from twice import double\ndef test_double():\n    assert double(2) == 4\n",
    }
    _, out = project(files, "twice.py", "--tests", "test_twice.py")
    assert "Ran 1 tests to see" in out


@pytest.mark.parametrize("disabled", ["", "-p no:cov -p no:xdist", "-p no:cacheprovider", "every plugin"])
def test_plugins_that_measure_or_spread_the_tests_are_turned_off_if_they_are_on(project, tmp_path, disabled):
    asked = "--cov=twice --cov-report=xml -n2" if disabled in ("", "-p no:cacheprovider") else ""
    files = {
        "twice.py": "class Twice:\n    async def double(self, x: int):\n        return x * 2\n",
        "pytest.ini": f"[pytest]\naddopts = {asked} {disabled.replace('every plugin', '')}\n",
        "test_twice.py": "import asyncio\nfrom twice import Twice\n"
        "def test_double():\n    assert asyncio.run(Twice().double(2)) == 4\n",
    }
    first = "import os; os.environ['PYTEST_DISABLE_PLUGIN_AUTOLOAD'] = '1'" if disabled == "every plugin" else ""
    _, out = project(files, "twice.py", "--tests", "test_twice.py", first=first)
    assert "Ran 1 tests to see" in out
    assert "to make their async calls at once (all pairs" in out
    assert not list(tmp_path.glob("*cov*"))


def test_a_plugin_that_looks_at_the_file_it_writes_to_can_be_loaded(project):
    files = {
        "twice.py": "def double(x: int):\n    return x * 2\n",
        "loud.py": "import sys\n\nIS_TERMINAL = sys.stderr.fileno() > 0 and sys.stdout.fileno() > 0\n",
        "pytest.ini": "[pytest]\naddopts = -p loud\n",
        "test_twice.py": "from twice import double\ndef test_double():\n    assert double(2) == 4\n",
    }
    _, out = project(files, "twice.py", "--tests", "test_twice.py")
    assert "Ran 1 tests to see" in out


def test_every_path_a_test_reaches_is_varied_however_late_the_test(project):
    code = (
        "def say(number, language):\n"
        "    if language == 'late':\n        whole, part = str(number).split('.')\n"
        "        return whole + ' and ' + part\n"
        "    return str(number) + language\n"
    )
    early = "".join(f"def test_{n}():\n    assert say({n}, 'l{n}')\n" for n in range(700))
    tests = f"from say import say\n{early}def test_z():\n    assert say(1.5, 'late') == '1 and 5'\n"
    _, out = project({"say.py": code, "test_say.py": tests}, "say.py", "--tests", "test_say.py")
    assert "ValueError: not enough values to unpack (expected 2, got 1)" in out


def test_what_every_caller_expects_is_no_finding(project):
    code = (
        "class Pile:\n    def __init__(self):\n        self.items = ['a']\n\n"
        "    def pop(self):\n        return self.items.pop()\n\n    def last(self):\n        return self.items[-1]\n"
    )
    tests = "from pile import Pile\ndef test_it():\n    p = Pile()\n    assert p.last() == p.pop() == 'a'\n"
    _, out = project({"pile.py": code, "test_pile.py": tests}, "pile.py", "--tests", "test_pile.py")
    assert "after Pile.pop(), then Pile.last()" in out
    assert "after Pile.pop(), then Pile.pop()" not in out


def test_a_base_class_no_test_makes_an_object_of_is_not_judged_by_one(project):
    code = (
        "class Base:\n    size = None\n\n    def double(self):\n        return self.size * 2\n\n"
        "class Small(Base):\n    size = 1\n"
    )
    tests = "from sizes import Small\ndef test_it():\n    assert Small().double() == 2\n"
    _, out = project({"sizes.py": code, "test_sizes.py": tests}, "sizes.py", "--tests", "test_sizes.py")
    assert "tla-py doesn't check the class Base: its tests only make objects of the classes built on it" in out
    assert "TypeError" not in out


def test_one_function_that_fails_in_two_places_is_reported_twice(project):
    code = "def pick(row, kind):\n    if kind == 'a':\n        return row[2]\n    return 6 // len(row)\n"
    tests = (
        "from pick import pick\ndef test_it():\n"
        "    assert pick([1, 2, 3], 'a') == 3\n    assert pick([1, 2, 3], 'b') == 2\n"
    )
    _, out = project({"pick.py": code, "test_pick.py": tests}, "pick.py", "--tests", "test_pick.py")
    assert "IndexError: list index out of range at pick.py:3" in out
    assert "by zero at pick.py:4" in out


def test_what_neither_a_test_nor_a_hint_describes_is_left_out_by_name(project):
    code = "def used(text):\n    return text[0]\n\ndef unused(row):\n    return row['a'][5]\n"
    tests = "from two import used\ndef test_it():\n    assert used('ab') == 'a'\n"
    _, out = project({"two.py": code, "test_two.py": tests}, "two.py", "--tests", "test_two.py")
    assert "tla-py calls no unused: its tests never call it, and it has no type hints" in out


def test_an_error_a_library_made_to_be_raised_is_no_finding(project):
    code = "import json\n\ndef first(text):\n    return json.loads(text)[0]\n"
    tests = "from read import first\ndef test_it():\n    assert first('[1, 2]') == 1\n"
    _, out = project({"read.py": code, "test_read.py": tests}, "read.py", "--tests", "test_read.py")
    assert "JSONDecodeError" not in out
    assert "IndexError: list index out of range at read.py:4" in out


def test_more_failing_places_than_are_shown_are_counted(project):
    lines = "".join(f"    if at == {n}:\n        return row[{n}]\n" for n in range(8))
    code = f"def pick(row, at):\n{lines}    return None\n"
    calls = [f"def test_{n}():\n    assert pick([0, 1, 2, 3, 4, 5, 6, 7], {n}) == {n}\n" for n in range(8)]
    tests = f"from pick import pick\n{''.join(calls)}"
    _, out = project({"pick.py": code, "test_pick.py": tests}, "pick.py", "--tests", "test_pick.py")
    assert out.count("IndexError: list index out of range at pick.py") == 5
    assert "and 3 more places where calls fail" in out


def test_a_search_that_takes_too_long_stops_and_says_so(project):
    files = {
        "meter.py": (
            "class Meter:\n    def __init__(self):\n        self.seen = 0\n\n"
            "    def tick(self):\n        self.seen += sum(range(400_000)) > 0\n"
        ),
        "test_meter.py": "from meter import Meter\ndef test_it():\n    Meter().tick()\n",
    }
    soon = "from tla_py import doubts; doubts.SEARCH_SECONDS = 0.2"
    _, out = project(files, "meter.py", "--tests", "test_meter.py", first=soon)
    assert "tla-py stopped looking for crashes after 0.2 seconds: there may be more." in out


def test_tests_that_run_threads_of_their_own_are_recorded(project):
    code = (
        "class Counter:\n    def __init__(self):\n        self.n = 0\n\n    def up(self, by):\n        self.n += by\n"
    )
    tests = (
        "import os, threading\nfrom counter import Counter\n\n"
        "def test_threads(tmp_path):\n    counter = Counter()\n\n"
        "    def work(name):\n        for n in range(200):\n            counter.up(1)\n"
        "            (tmp_path / f'{name}{n}').write_text('x')\n\n"
        "    threads = [threading.Thread(target=work, args=(name,)) for name in 'abcd']\n"
        "    for thread in threads:\n        thread.start()\n    for thread in threads:\n        thread.join()\n"
        "    assert len(os.listdir(tmp_path)) == 800\n\n"
        "def test_folder(tmp_path):\n    os.chdir(tmp_path)\n"
    )
    _, out = project({"counter.py": code, "test_counter.py": tests}, "counter.py", "--tests", "test_counter.py")
    assert "Ran 2 tests to see what they call the code with." in out
    assert "failed" not in out.partition("Ran 2")[0] and "(1 failed)" not in out


def test_an_answer_is_no_rule_and_what_the_code_prints_is_not_shown(project):
    code = (
        "def is_windows() -> bool:\n    print('asked')\n    return False\n\n"
        "def last(row):\n    print(row)\n    return row[-1]\n"
    )
    tests = "from ask import is_windows, last\ndef test_it():\n    assert not is_windows() and last([1]) == 1\n"
    _, out = project({"ask.py": code, "test_ask.py": tests}, "ask.py", "--tests", "test_ask.py")
    assert "Invariant" not in out
    assert "asked" not in out
    assert "IndexError: list index out of range at ask.py:7" in out


def test_a_class_named_like_a_built_in_does_not_hide_it(project):
    code = (
        "class Bool:\n    def __init__(self, on):\n        self.on = on\n\n"
        "    def flip(self):\n        self.on = bool(not self.on)\n"
    )
    tests = "from flag import Bool\ndef test_it():\n    Bool(True).flip()\n"
    _, out = project({"flag.py": code, "test_flag.py": tests}, "flag.py", "--tests", "test_flag.py")
    assert "not callable" not in out
    assert "called 1 of Bool" in out


def test_a_crash_tla_py_itself_causes_is_not_reported(project):
    code = (
        "import datetime\n\nseen = []\n\nclass Day(datetime.datetime):\n    note = 'x'\n\n"
        "def stamp(name):\n    seen.append(name)\n    day = datetime.datetime(2024, 1, 1)\n"
        "    if type(day) is not type(KNOWN):\n        return day.note\n    return name[0]\n\n"
        "KNOWN = datetime.datetime(2024, 1, 1)\n"
    )
    tests = "from days import stamp\ndef test_it():\n    assert stamp('ab') == 'a'\n"
    _, out = project({"days.py": code, "test_days.py": tests}, "days.py", "--tests", "test_days.py")
    assert "has no attribute 'note'" not in out
    assert "IndexError: string index out of range" in out


def test_a_value_python_refuses_as_it_was_passed_is_no_finding(project):
    code = (
        "def whole(text):\n    return int(text)\n\n"
        "def total(text):\n    return sum(int(part) for part in text.split('+'))\n"
    )
    tests = "from add import total, whole\ndef test_it():\n    assert whole('12') == 12 and total('1+2') == 3\n"
    _, out = project({"add.py": code, "test_add.py": tests}, "add.py", "--tests", "test_add.py")
    assert "at add.py:2" not in out
    assert "at add.py:5" in out


def test_a_crash_breaks_no_rule_and_is_looked_for_apart(project):
    code = (
        "import tla_py as tla\n\ntaken = 0\n\ndef first(row: list[int]) -> int:\n    global taken\n"
        "    taken = min(taken + 1, 2)\n    return row[0]\n\n"
        "@tla.invariant\ndef never_negative() -> bool:\n    return taken >= 0\n"
    )
    tests = "from row import first\ndef test_it():\n    assert first([1]) == 1\n"
    ended, out = project({"row.py": code, "test_row.py": tests}, "row.py", "--tests", "test_row.py")
    assert "No error has been found" in out
    assert "IndexError: list index out of range" in out.partition("Worth a look")[2]
    assert ended == 0


def test_a_call_that_is_stopped_later_leaves_the_others_of_its_function(project):
    code = (
        "import tla_py as tla\n\narmed = False\nused = 0\n\ndef arm():\n    global armed\n    armed = True\n\n"
        "def use(write: bool):\n    global used\n    if armed and write:\n        open('out', 'w')\n"
        "    if armed:\n        used = min(used + 1, 3)\n\n"
        "@tla.invariant\ndef used_little() -> bool:\n    return used < 3\n"
    )
    tests = "from tool import arm, use\ndef test_it():\n    use(True)\n    arm()\n    use(False)\n"
    ended, out = project({"tool.py": code, "test_tool.py": tests}, "tool.py", "--tests", "test_tool.py")
    assert "Invariant used_little is violated" in out
    assert ended == 12


def test_an_object_that_shares_a_list_with_its_module_still_does(project):
    code = (
        "import tla_py as tla\n\nitems = []\n\ndef clear():\n    items.clear()\n\n"
        "class Basket:\n    def __init__(self):\n        self.items = items\n\n"
        "    def put(self, what):\n        if len(self.items) < 2:\n            self.items.append(what)\n\n"
        "    @tla.invariant\n    def holds_the_items(self) -> bool:\n        return self.items is items\n"
    )
    tests = "from shop import Basket\ndef test_it():\n    Basket().put('a')\n"
    ended, out = project({"shop.py": code, "test_shop.py": tests}, "shop.py", "--tests", "test_shop.py")
    assert "holds_the_items is violated" not in out
    assert ended == 0


def test_a_copy_that_never_ends_in_a_thread_of_a_test_does_not_hang_it(project):
    code = (
        "class Endless:\n    def __deepcopy__(self, memo):\n        while True:\n            pass\n\n"
        "def size(thing, count):\n    return [1, 2][count]\n"
    )
    tests = (
        "import threading\nfrom sizes import Endless, size\ndef test_it():\n"
        "    thread = threading.Thread(target=size, args=(Endless(), 0))\n    thread.start()\n    thread.join()\n"
        "    assert size('a', 1) == 2\n"
    )
    _, out = project({"sizes.py": code, "test_sizes.py": tests}, "sizes.py", "--tests", "test_sizes.py")
    assert "Ran 1 tests to see" in out


def test_a_file_a_test_is_the_first_to_import_is_put_back_too(project):
    files = {
        "settings.py": "names = []\n",
        "tool.py": (
            "def add(name):\n    import settings\n    settings.names.append(name)\n\n"
            "class Tool:\n    def __init__(self):\n        self.on = True\n\n"
            "    def many(self):\n        import settings\n        return [0, 1][len(settings.names)]\n"
        ),
        "test_tool.py": (
            "from tool import Tool, add\ndef test_it():\n    assert Tool().many() == 0\n"
            "    for name in 'abc':\n        add(name)\n"
        ),
    }
    _, out = project(files, "tool.py", "--tests", "test_tool.py", "--class", "Tool")
    assert "called 1 of Tool" in out
    assert "IndexError" not in out


def test_tests_that_can_not_be_loaded_are_counted(project):
    files = {"shelf.py": SHELF, "test_shelf.py": SHELF_TESTS, "test_other.py": "import missing_library\n"}
    _, out = project(files, "shelf.py", "--tests", "test_shelf.py", "--tests", "test_other.py")
    assert "Ran 2 tests (1 files of tests couldn't be loaded) to see" in out


def test_an_error_in_a_callback_of_a_test_is_no_finding(project):
    code = (
        "class Rows:\n    def __init__(self, rows):\n        self.rows = rows\n\n"
        "    def best(self, key):\n        return max(self.rows, key=key)\n\n"
        "    def last(self):\n        return self.rows[-1]\n"
    )
    tests = (
        "from rows import Rows\nclass Row:\n    size = 1\n\n"
        "def test_objects():\n    assert Rows([Row()]).best(lambda row: row.size)\n"
        "def test_numbers():\n    assert Rows([1, 2]).best(abs) == 2 == Rows([1, 2]).last()\n"
        "def test_empty():\n    assert Rows([]).rows == []\n    Rows([]).best(len) if Rows([1]).last() == 0 else None\n"
    )
    _, out = project({"rows.py": code, "test_rows.py": tests}, "rows.py", "--tests", "test_rows.py")
    assert "has no attribute 'size'" not in out


def test_the_emptiest_object_the_tests_made_is_always_tried(project):
    code = (
        "class Rows:\n    def __init__(self, rows):\n        self.rows = rows\n\n    def size(self):\n"
        "        return len(self.rows)\n\n    def first(self):\n        return self.rows[0]\n"
    )
    many = "".join(
        f"def test_{n}():\n    assert Rows(list(range({n}, 0, -1))).size() == {n}\n" for n in range(90, 0, -1)
    )
    tests = f"from rows import Rows\n{many}def test_none():\n    assert Rows([]).size() == 0\n"
    _, out = project({"rows.py": code, "test_rows.py": tests}, "rows.py", "--tests", "test_rows.py")
    assert "IndexError: list index out of range" in out
    assert "after Rows.first()" in out


def test_every_argument_is_tried_empty(project):
    code = (
        "class Sheet:\n    def __init__(self, rows):\n        self.rows = rows\n\n    @classmethod\n"
        "    def read(cls, text=None, path=None):\n        return cls((text or path.read_text()).split(','))\n"
    )
    tests = "from sheet import Sheet\ndef test_it():\n    assert Sheet.read('a,b').rows == ['a', 'b']\n"
    ended, out = project({"sheet.py": code, "test_sheet.py": tests}, "sheet.py", "--tests", "test_sheet.py")
    assert "AttributeError: 'NoneType' object has no attribute 'read_text'" in out
    assert "after Sheet.read('', None)" in out
    assert ended == 3


def test_a_file_of_functions_and_classes_without_a_rule_has_no_verdict(project):
    code = "def one():\n    return 1\n\nclass Two:\n    def two(self):\n        return 2\n"
    tests = "from few import Two, one\ndef test_it():\n    assert one() + Two().two() == 3\n"
    assert project({"few.py": code, "test_few.py": tests}, "few.py", "--tests", "test_few.py")[0] == 3


def test_a_long_argument_is_shown_short(project):
    tests = "from last import last\ndef test_it():\n    assert last(['word'] * 900, 3) == 'word'\n"
    code = "def last(words, at):\n    return words[-at]\n"
    _, out = project({"last.py": code, "test_last.py": tests}, "last.py", "--tests", "test_last.py")
    assert "IndexError" in out
    assert max(map(len, out.splitlines())) < 500


def test_a_library_refusing_what_the_code_gives_it_is_a_finding(project):
    code = (
        "from pathlib import Path\n\ndef read(text: str | None = None, path: str | None = None):\n"
        "    return text.split() if text else Path(path).read_text().split()\n"
    )
    tests = "from words import read\ndef test_it():\n    assert read('a b') == ['a', 'b']\n"
    _, out = project({"words.py": code, "test_words.py": tests}, "words.py", "--tests", "test_words.py")
    assert "TypeError: argument should be a str or an os.PathLike" in out
    assert "after read('', None)" in out


def test_code_that_swallows_a_refusal_does_not_go_on_as_if_it_had_failed(project):
    code = (
        "def save(text, path=None):\n    try:\n        open(path or 'out', 'w').close()\n    except:\n"
        "        return [][0]\n    return text\n"
    )
    tests = "from store import save\ndef test_it(tmp_path):\n    assert save('a', tmp_path / 'x') == 'a'\n"
    _, out = project({"store.py": code, "test_store.py": tests}, "store.py", "--tests", "test_store.py")
    assert "tla-py calls no save: it writes a file" in out
    assert "IndexError" not in out


def test_a_method_the_check_of_a_rule_leaves_out_is_named(project):
    code = (
        "import tla_py as tla\n\nclass Feed:\n    def __init__(self):\n        self.rows = None\n\n"
        "    def open(self):\n        self.rows = (n for n in range(3))\n\n"
        "    def close(self):\n        self.rows = None\n\n"
        "    @tla.invariant\n    def is_fine(self) -> bool:\n        return True\n"
    )
    tests = "from feed import Feed\ndef test_it():\n    Feed().close()\n    Feed().open()\n"
    _, out = project({"feed.py": code, "test_feed.py": tests}, "feed.py", "--tests", "test_feed.py")
    assert "tla-py calls no Feed.open: " in out
    assert "1 starting objects, 1 methods, 1 invariants" in out


def test_two_objects_that_print_alike_are_not_taken_for_each_other(project):
    code = (
        "class Token:\n    def __init__(self, n):\n        self.n = n\n\n"
        "    def __repr__(self):\n        return 'Token()'\n\n"
        "armed = []\n\ndef arm():\n    armed.append(1)\n\n"
        "def use(token):\n    if token.n:\n        return 1\n    return 6 // (1 - len(armed))\n"
    )
    tests = "from tool import Token, arm, use\ndef test_it():\n    use(Token(1))\n    use(Token(0))\n    arm()\n"
    _, out = project({"tool.py": code, "test_tool.py": tests}, "tool.py", "--tests", "test_tool.py")
    assert "ZeroDivisionError" in out


def test_a_method_that_gives_a_library_the_wrong_type_is_a_finding(project):
    code = (
        "from pathlib import Path\n\nclass Reader:\n    def __init__(self):\n        self.count = 0\n\n"
        "    def read(self, text=None, path=None):\n"
        "        return text.split() if text else Path(path).read_text().split()\n"
    )
    tests = "from words import Reader\ndef test_it():\n    assert Reader().read('a b') == ['a', 'b']\n"
    _, out = project({"words.py": code, "test_words.py": tests}, "words.py", "--tests", "test_words.py")
    assert "TypeError: argument should be a str or an os.PathLike" in out


def test_a_queue_with_a_call_waiting_on_it_can_be_shown(project):
    code = (
        "import asyncio\n\nclass Slot:\n    def __init__(self):\n        self.queue = asyncio.Queue(maxsize=1)\n\n"
        "    async def put(self, value):\n        await self.queue.put(value)\n\n"
        "    async def get(self):\n        return await self.queue.get()\n"
    )
    tests = (
        "import asyncio\nfrom jobs import Slot\n\nasync def go():\n    slot = Slot()\n"
        "    await slot.put('a')\n    assert await slot.get() == 'a'\n\n"
        "def test_run():\n    asyncio.run(go())\n"
    )
    ended, out = project({"jobs.py": code, "test_jobs.py": tests}, "jobs.py", "--tests", "test_jobs.py")
    assert "Traceback" not in out
    assert "tla-py also called 2 of Slot" in out
    assert ended == 3


def test_an_index_or_a_date_part_a_caller_chose_is_no_finding(project):
    code = (
        "import datetime\n\nclass Day(datetime.date):\n    def __new__(cls, year, month, day):\n"
        "        return datetime.date.__new__(cls, year, month, day)\n\n    def moved(self, *parts, **named):\n"
        "        return self.replace(*parts, **named)\n\n"
        "def nth(rows, index):\n    return rows[index]\n\ndef word(text, index):\n    return text.split()[index]\n"
    )
    tests = (
        "from days import Day, nth, word\n"
        "def test_day():\n    assert Day(2024, 1, 31).moved(year=2019).year == 2019\n"
        "def test_nth():\n    assert nth(['a', 'b', 'c'], 2) == 'c'\n"
        "def test_word():\n    assert word('a b', 0) == 'a'\n"
    )
    _, out = project({"days.py": code, "test_days.py": tests}, "days.py", "--tests", "test_days.py")
    assert "ValueError" not in out
    assert "after nth(['a', 'b', 'c']" not in out
    # The first of no words is about the text, though a caller chose the 0.
    assert "after word('', 0)" in out


def test_a_type_error_between_two_tests_of_a_class_is_no_finding(project):
    code = (
        "import operator\n\nclass Total:\n    def __init__(self, start):\n        self.start = start\n"
        "        self.add = operator.add\n        self.names = None\n\n"
        "    def over(self, rows):\n        total = self.start\n        for row in iter(rows):\n"
        "            total = self.add(total, row)\n        return total\n\n"
        "    def named(self, name):\n        return self.names + [name]\n\n"
        "    def name(self, name):\n        self.names = [name]\n"
    )
    tests = (
        "from total import Total\n"
        "def test_numbers():\n    assert Total(0).over([1, 2]) == 3\n"
        "def test_lists():\n    assert Total([]).over([[1], [2]]) == [1, 2]\n"
        "def test_named():\n    t = Total(0)\n    t.name('a')\n    assert t.named('b') == ['a', 'b']\n"
    )
    _, out = project({"total.py": code, "test_total.py": tests}, "total.py", "--tests", "test_total.py")
    assert "after Total.over" not in out
    assert "after Total.named('" in out


def test_calls_with_a_long_chain_of_objects_are_compared(project):
    code = (
        "class Node:\n    def __init__(self, after=None):\n        self.after = after\n\n"
        "    def __deepcopy__(self, memo):\n        return self\n\n"
        "def second(node, rows):\n    return node.after, rows[0]\n"
    )
    tests = (
        "import functools\nfrom chain import Node, second\n\n"
        "def test_it():\n    long = functools.reduce(lambda after, _: Node(after), range(400), None)\n"
        "    assert second(long, ['a'])[1] == 'a'\n"
    )
    _, out = project({"chain.py": code, "test_chain.py": tests}, "chain.py", "--tests", "test_chain.py")
    assert "can't load" not in out
    assert "IndexError: list index out of range at chain.py:9" in out


def test_an_object_that_answers_no_question_about_itself_is_left_alone(project):
    """Pydantic keeps one in every model class until the model is built."""
    code = (
        "class Unbuilt:\n    __slots__ = ('why',)\n\n    def __init__(self, why):\n        self.why = why\n\n"
        "    def __getattr__(self, name):\n        raise RuntimeError(self.why)\n\n"
        "schema = Unbuilt('build me first')\n\ndef first(rows):\n    return rows[0]\n"
    )
    tests = "from lazy import first\ndef test_it():\n    assert first(['a']) == 'a'\n"
    _, out = project({"lazy.py": code, "test_lazy.py": tests}, "lazy.py", "--tests", "test_lazy.py")
    assert "after first([])" in out


def test_a_sampled_constructor_adds_to_the_objects_its_tests_made(project):
    code = (
        "import tla_py as tla\n\nclass Wide:\n"
        "    def __init__(self, a: int, b: int, c: int, d: int, e: int):\n        self.all = (a, b, c, d, e)\n\n"
        "    def clear(self) -> None:\n        self.all = (1,)\n\n"
        "    @tla.invariant\n    def has_no_zero(self) -> bool:\n        return 0 not in self.all\n"
    )
    tests = "from wide import Wide\ndef test_it():\n    Wide(1, 1, 1, 1, 1).clear()\n"
    files = {"wide.py": code, "test_wide.py": tests}
    assert project(files, "wide.py", "--max-states", "300")[0] == 12
    assert project(files, "wide.py", "--max-states", "300", "--tests", "test_wide.py")[0] == 12


def test_the_time_for_crashes_ends_a_search_of_async_calls_too(project):
    code = "class Slow:\n    def __init__(self):\n        self.n = 0\n\n    async def go(self):\n        self.n += 1\n"
    tests = "import asyncio\nfrom slow import Slow\ndef test_it():\n    asyncio.run(Slow().go())\n"
    soon = "import tla_py.doubts\ntla_py.doubts.SEARCH_SECONDS = 0"
    files = {"slow.py": code, "test_slow.py": tests}
    _, out = project(files, "slow.py", "--tests", "test_slow.py", first=soon)
    assert "tla-py stopped looking for crashes after 0 seconds" in out


def test_a_rule_that_raises_after_a_call_is_a_verdict(project):
    code = (
        "import tla_py as tla\n\nn = 0\n\ndef put(value):\n    global n\n    n = value\n\n"
        "@tla.invariant\ndef is_fine() -> bool:\n    return 1 // (1 - n) > 0\n"
    )
    tests = "from puts import put\ndef test_it():\n    put(1)\n"
    ended, out = project({"puts.py": code, "test_puts.py": tests}, "puts.py", "--tests", "test_puts.py")
    assert "Check is_fine raised ZeroDivisionError" in out
    assert ended == 12


def test_files_that_import_one_another_are_recorded_whatever_their_order(project):
    files = {
        "first.py": "import second\n\ndef head(rows):\n    return second.top(rows)\n",
        "second.py": "def top(rows):\n    return rows[0]\n",
        "test_both.py": "import second\ndef test_it():\n    assert second.top(['a']) == 'a'\n",
    }
    for order in (["first.py", "second.py"], ["second.py", "first.py"]):
        _, out = project(files, *order, "--tests", "test_both.py")
        assert "after top([])" in out


@pytest.mark.parametrize("name", ["google.auth.names", "auth.names"])
def test_a_package_in_a_folder_without_an_init_is_recorded_by_either_name(name: str, project):
    files = {
        "google/auth/__init__.py": "",
        "google/auth/parts.py": "asked = []\n",
        "google/auth/names.py": (
            "from . import parts\n\ndef initial(row):\n    parts.asked.append(row)\n"
            "    return row['name'].split()[0][0]\n"
        ),
        "conftest.py": "import sys\nsys.path.append('google')\n",
        "test_names.py": (
            f"from {name} import initial\nfrom {name.replace('names', 'parts')} import asked\n"
            "def test_it():\n    assert initial({'name': 'Ada'}) == 'A'\n    assert len(asked) == 1\n"
        ),
    }
    _, out = project(files, "google/auth/names.py", "--tests", "test_names.py")
    assert "Ran 1 tests to see" in out
    assert "IndexError: list index out of range at names.py:5" in out


def test_arguments_that_call_themselves_equal_are_both_kept(project):
    code = (
        "import dataclasses\nimport tla_py as tla\n\nlast = 1\n\n"
        "@dataclasses.dataclass(frozen=True)\nclass Job:\n    name: str\n"
        "    size: int = dataclasses.field(compare=False)\n\n"
        "def run(job):\n    global last\n    last = job.size\n\n"
        "@tla.invariant\ndef is_some() -> bool:\n    return last > 0\n"
    )
    tests = "from jobs import Job, run\ndef test_it():\n    run(Job('a', 5))\n    run(Job('a', -5))\n"
    ended, out = project({"jobs.py": code, "test_jobs.py": tests}, "jobs.py", "--tests", "test_jobs.py")
    assert ended == 12
    assert "is_some" in out


def test_a_call_one_object_can_not_make_is_made_on_another(project):
    code = (
        "class Worker:\n    def __init__(self, quiet):\n        self.quiet = quiet\n\n"
        "    def read(self, rows):\n        if not self.quiet:\n            open('log', 'w').close()\n"
        "        return rows[0]\n"
    )
    tests = (
        "from worker import Worker\n"
        "def test_logs():\n    assert Worker('').read(['a']) == 'a'\n"
        "def test_quiet():\n    assert Worker('yes').read(['b']) == 'b'\n"
    )
    _, out = project({"worker.py": code, "test_worker.py": tests}, "worker.py", "--tests", "test_worker.py")
    assert "after Worker.read([])" in out


def test_what_the_code_prints_is_kept_nowhere():
    with silent():
        print("a line")
        assert sys.stdout.getvalue() == ""


def test_the_pairs_of_a_long_text_are_found_at_once():
    words = ["a", " "] * 20_000 + ["(", "b", ")", "[", "]", '"', "c", '"']
    started = time.process_time()
    assert [(words[opened], words[closed]) for opened, closed in _pairs(words)] == [("(", ")"), ('"', '"')]
    assert time.process_time() - started < 1


def test_nothing_is_taken_from_a_test_that_fails(project):
    code = "def last(row):\n    return row[-1]\n\ndef first(row):\n    return row[0]\n"
    tests = (
        "from ends import first, last\n"
        "def test_broken():\n    assert last([1]) == 2\n\ndef test_fine():\n    assert first([1]) == 1\n"
    )
    _, out = project({"ends.py": code, "test_ends.py": tests}, "ends.py", "--tests", "test_ends.py")
    assert "Ran 2 tests (1 failed)" in out
    assert "tla-py calls no last: its tests never call it" in out
    assert "at ends.py:5" in out


def test_an_argument_is_kept_as_it_was_when_the_call_started(project):
    code = (
        "items = []\n\ndef consume(held):\n    if len(held) == 3:\n        return held[3]\n"
        "    return held.pop() + held.pop()\n"
    )
    tests = (
        "from shop import consume, items\ndef test_it():\n    items.extend(['a', 'b'])\n"
        "    assert consume(items) == 'ba'\n"
    )
    _, out = project({"shop.py": code, "test_shop.py": tests}, "shop.py", "--tests", "test_shop.py")
    # Three items are one change away from the two it was given, and not from the none it left.
    assert "IndexError: list index out of range at shop.py:5" in out


def test_a_value_the_code_puts_in_its_argument_is_its_own(project):
    code = (
        "def total(row):\n    if len(row) == 2:\n        row.append('bad')\n    return sum(int(part) for part in row)\n"
    )
    tests = "from add import total\ndef test_it():\n    assert total([1]) == 1 and total([1, 2, 3]) == 6\n"
    _, out = project({"add.py": code, "test_add.py": tests}, "add.py", "--tests", "test_add.py")
    assert "ValueError: invalid literal for int() with base 10: 'bad'" in out


def test_changing_an_input_runs_none_of_its_code(project, tmp_path):
    code = (
        "class Item:\n    def __repr__(self):\n        open('seen', 'a').write('x')\n        return 'Item()'\n\n"
        "def count(items):\n    return len(items)\n"
    )
    tests = "from things import Item, count\ndef test_it():\n    assert count({Item()}) == 1\n"
    project({"things.py": code, "test_things.py": tests}, "things.py", "--tests", "test_things.py")
    assert not (tmp_path / "seen").exists()

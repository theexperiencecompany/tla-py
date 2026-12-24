"""What rests on an input tla-py guessed is shown apart, and never decides the verdict."""

from pathlib import Path

import pytest

import tla_py
from tla_py.cli import main

CERTAIN = """
n = 0

def up(by: bool) -> None:
    global n
    n = min(n + by, 2)

def small() -> bool:
    return n <= {limit}
"""
GUESSED = """
def last(row):
    return row["items"].strip()[-1] if row["kind"] != "a" else ""
"""


@pytest.fixture
def run(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)

    def check(source: str, *options: str) -> tuple[int, str]:
        (tmp_path / "model.py").write_text(source)
        with pytest.raises(SystemExit) as stopped:
            main(["model.py", *options])
        return stopped.value.code, capsys.readouterr().out

    return check


def test_a_crash_only_a_guess_leads_to_does_not_fail_the_check(run):
    code, out = run(CERTAIN.format(limit=2) + GUESSED)
    assert code == 0
    verdict, _, further = out.partition("Worth a look")
    assert "No error has been found" in verdict
    assert "last" not in verdict
    assert "IndexError: string index out of range" in further
    assert "after last(" in further
    assert further.count("    if ") == 1
    assert "if row takes a dict with 'kind', 'items', going by how the code uses it" in further


def test_a_certain_finding_still_fails_and_comes_alone(run):
    code, out = run(CERTAIN.format(limit=1) + GUESSED)
    assert code == 12
    assert "Invariant small is violated" in out
    assert "Worth a look" not in out


def test_a_rule_a_guessed_call_breaks_is_worth_a_look(run):
    breaks = "\ndef jump(size):\n    global n\n    n = size - 0 + 10\n"
    code, out = run(CERTAIN.format(limit=2) + breaks)
    assert code == 0
    assert "Invariant small is violated" in out.partition("Worth a look")[2]


def test_a_file_of_nothing_but_guesses_claims_no_verdict(run):
    code, out = run(GUESSED)
    assert code == 3
    assert "no action or rule in it is certain" in out
    assert "No error has been found" not in out
    assert "Worth a look" in out


def test_guesses_that_lead_to_nothing_are_said_to(run):
    code, out = run(CERTAIN.format(limit=2) + "\ndef shout(text):\n    return text.upper()\n")
    assert code == 0
    assert "tla-py also called 1 more" in out
    assert "nothing to report" in out


CLASS = """
class Shelf:
    def __init__(self, items) -> None:
        self.items = [item.strip() for item in items]

    def first(self) -> str:
        return self.items[0]
"""


def test_a_class_made_with_a_guess_is_worth_a_look(run):
    code, out = run(CLASS)
    assert code == 3
    assert "IndexError: list index out of range" in out.partition("Worth a look")[2]
    assert "if Shelf is made with" in out


def test_with_hints_the_same_class_fails(run):
    code, out = run(CLASS.replace("items) ->", "items: list[str]) ->"))
    assert code == 12
    assert "Worth a look" not in out


WRONG_GUESS = {
    "an attribute it lacks": "def read(stream, really):\n    return handle(stream) if really == 'yes' else None\n\n"
    "def handle(it):\n    return getattr(it, 'chunks')()\n",
    "an operation it can't do": "import operator\n\ndef grow(size, really):\n"
    "    return operator.add(size, 1) if really == 'yes' else size\n",
    "a key it lacks": "import operator\n\ndef name(row, really):\n"
    "    return operator.itemgetter('name')(row) if really == 'yes' else row.items()\n",
    "a value a built-in refuses": "import datetime\n\ndef start(year, really):\n"
    "    return datetime.date(year - 0, 1, 1) if really == 'yes' else year\n",
    "a refusal": "import helper\n\ndef load(text, really):\n"
    "    return helper.only_x(text) if really == 'yes' else text\n",
}


@pytest.mark.parametrize("why", WRONG_GUESS)
def test_an_error_about_the_guess_itself_is_no_finding(run, tmp_path, why: str):
    (tmp_path / "helper.py").write_text("def only_x(text):\n    if text != 'x':\n        raise ValueError('only x')\n")
    code, out = run(CERTAIN.format(limit=2) + WRONG_GUESS[why])
    assert code == 0
    assert "Worth a look" not in out, out


def test_a_missing_value_of_the_code_s_own_is_a_finding(run):
    source = "\nNAMES = {'a': 'x'}\n\ndef greet(who):\n    return NAMES.get(who).upper() if who.strip() else ''\n"
    _, out = run(CERTAIN.format(limit=2) + source)
    assert "AttributeError: 'NoneType' object has no attribute 'upper'" in out.partition("Worth a look")[2]


def test_a_file_that_does_not_load_is_said_plainly(run):
    code, out = run("import no_such_module\n")
    assert code == 3
    assert "can't load model.py: ModuleNotFoundError: No module named 'no_such_module'" in out


def test_a_file_of_nothing_but_guesses_exits_as_one_not_checked(run):
    assert run(GUESSED)[0] == 3
    assert run(CLASS)[0] == 3


def test_a_certain_invariant_of_a_class_is_checked_without_certain_methods(run):
    code, out = run(
        "import tla_py as tla\n\nclass Full:\n    def __init__(self) -> None:\n        self.n = 10\n\n"
        "    def change(self, by=0):\n        self.n += by\n\n"
        "    @tla.invariant\n    def small(self) -> bool:\n        return self.n < 5\n"
    )
    assert code == 12
    assert "Invariant Full.small is violated" in out


def test_a_guessed_state_that_can_not_be_followed_leaves_the_verdict(run):
    code, out = run(
        CERTAIN.format(limit=2)
        + "\nheld = None\n\ndef keep(text):\n    global held\n    held = (c for c in text.strip())\n"
    )
    assert code == 0
    assert "No error has been found" in out
    assert "can't follow" in out


def test_trials_leave_other_files_as_they_were(run, tmp_path):
    (tmp_path / "store.py").write_text("n = 0\n")
    code, out = run(
        "def bump(text):\n    import store\n    store.n += len(text.strip()) + 1\n\ndef idle(by: bool) -> None: ...\n\n"
        "def untouched() -> bool:\n    import store\n    return store.n == 0\n"
    )
    assert code == 0, out
    assert "No error has been found" in out


@pytest.mark.parametrize("prefix", ["", "async "])
def test_a_guessed_call_writes_nothing_even_after_waiting(run, tmp_path, prefix: str):
    wait = "    await asyncio.sleep(0)\n" if prefix else ""
    run(
        CERTAIN.format(limit=2)
        + f"\nimport asyncio\n\n{prefix}def save(text):\n    size = len(text.strip())\n{wait}"
        + "    if size and n == 2:\n        open('made', 'w').close()\n"
    )
    assert not (tmp_path / "made").exists()


def test_an_error_while_making_the_one_to_raise_is_a_finding(run):
    source = "\ndef check(text):\n    if text.strip() == 'bad':\n        raise ValueError([][len(text) - 3])\n"
    _, out = run(CERTAIN.format(limit=2) + source)
    assert "IndexError: list index out of range" in out.partition("Worth a look")[2]


def test_compile_leaves_guesses_out(tmp_path):
    path = tmp_path / "model.py"
    path.write_text(CERTAIN.format(limit=2) + "\ndef jump(size):\n    global n\n    n = size - 0 + 10\n")
    assert "jump" not in tla_py.compile(path).module

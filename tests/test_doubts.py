"""What rests on an input tla-py guessed is shown apart, and never decides the verdict."""

from pathlib import Path

import pytest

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
    assert code == 0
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
    assert code == 0
    assert "IndexError: list index out of range" in out.partition("Worth a look")[2]
    assert "if Shelf is made with" in out


def test_with_hints_the_same_class_fails(run):
    code, out = run(CLASS.replace("items) ->", "items: list[str]) ->"))
    assert code == 12
    assert "Worth a look" not in out

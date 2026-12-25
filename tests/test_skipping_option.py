"""When orders are skipped: when asked to, and then a pass says so, or to look for bugs past --max-states."""

from pathlib import Path

import pytest

from tests.test_orders import HEADER, LOCKS, UNRELATED
from tla_py import async_check
from tla_py.checker import check
from tla_py.cli import main
from tla_py.cli_model import EXIT_CODES
from tla_py.model import load_model
from tla_py.outside import forgetting_imports
from tla_py.tasks import ReplayDivergedError, UnkeyableValueError
from tla_py.verdict import Outcome, Result

WEAKER = "so this is weaker than a pass without --skip-orders."
FOUND_NOTHING = "A search that skips orders which shouldn't matter found nothing either."
BROKEN_DEEP = UNRELATED.replace("return True", "return _peek('b3') is None or _peek('a3') is None")


def said(tmp_path: Path, capsys: pytest.CaptureFixture[str], source: str, *options: str) -> tuple[object, str]:
    path = tmp_path / "model.py"
    path.write_text(HEADER + source)
    with pytest.raises(SystemExit) as stopped:
        main([str(path), "--max-faults", "0", *options])
    return stopped.value.code, capsys.readouterr().out


def test_no_order_is_skipped_unless_asked(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    code, output = said(tmp_path, capsys, UNRELATED)
    assert code == 0
    assert "weaker" not in output
    assert "1,919 distinct" in output


def test_a_pass_that_skipped_orders_says_it_is_weaker(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    code, output = said(tmp_path, capsys, UNRELATED, "--skip-orders")
    assert code == 0
    assert "54 distinct" in output
    assert WEAKER in output


def test_a_model_without_redis_says_why_no_order_was_skipped(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    path = tmp_path / "model.py"
    path.write_text(
        "import asyncio\n\nn = 0\n\n\nasync def add() -> None:\n    global n\n    await asyncio.sleep(0)\n    n = 1\n"
        "\n\ndef is_small() -> bool:\n    return n < 2\n"
    )
    with pytest.raises(SystemExit) as stopped:
        main([str(path), "--skip-orders", "--engine", "python"])
    output = capsys.readouterr().out
    assert stopped.value.code == 0
    assert "Took async steps in every order: without a Redis stand-in" in output
    assert "weaker" not in output


# ------------------------------------------------------------- past the limit


def past_the_limit(tmp_path: Path, source: str, **settings: object) -> Result:
    path = tmp_path / "model.py"
    path.write_text(HEADER + source)
    limits = {"max_states": 120, "max_tasks": 2, "max_faults": 0, "should_check_deadlock": False, **settings}
    with forgetting_imports():
        return check(load_model(path), is_strict_throws=False, looks_past_bound=True, **limits)  # type: ignore[arg-type]


def test_a_bug_past_the_limit_is_found_and_replays(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    code, output = said(tmp_path, capsys, BROKEN_DEEP, "--max-states", "120")
    assert code == EXIT_CODES[Outcome.INVARIANT]
    assert "Invariant holds is violated." in output
    assert "Found by skipping orders, after the search of every order stopped at --max-states" in output
    schedule = output.split("--replay ")[1].splitlines()[0].strip("'")
    code, output = said(tmp_path, capsys, BROKEN_DEEP, "--replay", schedule)
    assert code == EXIT_CODES[Outcome.INVARIANT]
    assert "Invariant holds is violated." in output


@pytest.mark.parametrize("limit", ["20", "120"], ids=["which stops both", "which stops only the search of every order"])
def test_finding_nothing_past_the_limit_is_no_pass(limit: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    code, output = said(tmp_path, capsys, UNRELATED, "--max-states", limit)
    assert code == EXIT_CODES[Outcome.BOUND] == 2
    assert "the search is incomplete" in output
    assert FOUND_NOTHING in output
    assert "No error has been found" not in output
    assert "weaker" not in output


def test_with_the_option_the_limit_says_the_same(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    code, output = said(tmp_path, capsys, UNRELATED, "--max-states", "20", "--skip-orders")
    assert code == EXIT_CODES[Outcome.BOUND] == 2
    assert FOUND_NOTHING in output


def test_a_deadlock_past_the_limit_is_found(tmp_path: Path):
    """Each request reads a few keys of its own while it holds one lock and before it asks for the other."""
    source = LOCKS
    for lock in ("first", "second"):
        holding = f"    async with {lock}:\n        await r.get("
        many = f"    async with {lock}:\n        for i in range(6):\n            await r.get(f'{lock}{{i}}')\n"
        source = source.replace(f'{holding}"x")\n', many, 1)
    result = past_the_limit(tmp_path, source, max_states=250, should_check_deadlock=True)
    assert result.outcome is Outcome.DEADLOCK
    assert result.may_be_shorter


def test_a_trace_that_does_not_replay_stops_a_check_that_skips_orders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(async_check, "replay", lambda *_, **__: Result(Outcome.PASSED))
    with pytest.raises(ReplayDivergedError, match="running the same steps again doesn't break"):
        past_the_limit(tmp_path, BROKEN_DEEP, skip_orders=True)


def test_a_trace_that_does_not_replay_is_not_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    assert past_the_limit(tmp_path, BROKEN_DEEP).outcome is Outcome.INVARIANT
    monkeypatch.setattr(async_check, "replay", lambda *_, **__: Result(Outcome.PASSED))
    result = past_the_limit(tmp_path, BROKEN_DEEP)
    assert result.outcome is Outcome.BOUND
    assert not result.skipping_found_nothing


FLAG_ELSEWHERE = """
{at_the_top}
has_started = False


@tla.max_calls(1)
async def start() -> None:
    global has_started
    {in_a_step}
    has_started = True
    app.is_ready = True


@tla.max_calls(1)
async def look() -> None:
    for i in range(9):
        await r.get(f"c{{i}}")
    {in_a_step}
    if app.is_ready and not has_started:
        await r.set("bad", "1")


def never_ready_too_early() -> bool:
    return _peek("bad") is None
"""


@pytest.mark.parametrize(
    "where", [("import ready_app as app", ""), ("", "import ready_app as app")], ids=["at the top", "in a step"]
)
def test_what_the_first_search_left_behind_breaks_no_rule(where: tuple[str, str], tmp_path: Path):
    """The flag the search of every order set is still set after it, which no real run would start from."""
    (tmp_path / "ready_app.py").write_text("is_ready = False\n")
    source = FLAG_ELSEWHERE.format(at_the_top=where[0], in_a_step=where[1])
    result = past_the_limit(tmp_path, source, max_states=8)
    assert result.outcome is Outcome.BOUND
    assert not result.skipping_found_nothing


def test_a_module_only_a_call_imports_turns_skipping_off(tmp_path: Path):
    """What it holds before the first call is there to be seen only once a step has loaded it, and maybe changed it."""
    (tmp_path / "ready_app.py").write_text("is_ready = False\n")
    source = FLAG_ELSEWHERE.format(at_the_top="", in_a_step="import ready_app as app")
    result = past_the_limit(tmp_path, source, max_states=2_000, skip_orders=True)
    assert "ready_app, which only a call imports" in result.why_every_order


def test_a_module_loaded_by_its_name_stops_a_check_that_skips_orders(tmp_path: Path):
    (tmp_path / "ready_app.py").write_text("is_ready = False\n")
    source = FLAG_ELSEWHERE.format(
        at_the_top="import importlib", in_a_step='app = importlib.import_module("ready_app")'
    )
    with pytest.raises(UnkeyableValueError, match="a step changed ready_app, loaded as it ran, which tla-py can't put"):
        past_the_limit(tmp_path, source, max_states=2_000, skip_orders=True)

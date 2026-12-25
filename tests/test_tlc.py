"""TLC on the TLA+ translation must reach the same verdict as running the Python."""

import subprocess
import tempfile
import time
from pathlib import Path

import pytest

from tla_py import tlc_run
from tla_py.checker import check
from tla_py.crosscheck import find_differences
from tla_py.model import load_model
from tla_py.spec import CheckStatus
from tla_py.spec import check as check_spec
from tla_py.tlc import run_tlc
from tla_py.tlc_cache import CACHE_ENVIRONMENT_VARIABLE
from tla_py.translate import translate
from tla_py.verdict import Outcome

ROOT = Path(__file__).parent
TRANSLATABLE = [
    ROOT.parent / "examples" / "counter.py",
    ROOT.parent / "examples" / "bank.py",
    ROOT.parent / "examples" / "deposit.py",
    ROOT.parent / "examples" / "accounts.py",
    ROOT / "models" / "bank_fixed.py",
    ROOT / "models" / "deposit_fixed.py",
    ROOT / "models" / "user_throw.py",
    ROOT / "models" / "unset.py",
    ROOT / "models" / "try_lock.py",
    ROOT / "models" / "stuck.py",
    ROOT / "models" / "semantics" / "strings.py",
    ROOT / "models" / "semantics" / "unpacking.py",
    ROOT / "models" / "semantics" / "metrics.py",
    ROOT / "models" / "semantics" / "exceptions.py",
    ROOT / "models" / "semantics" / "conditional_effects.py",
    ROOT / "models" / "semantics" / "generators.py",
]


@pytest.mark.parametrize("path", TRANSLATABLE, ids=lambda path: path.stem)
@pytest.mark.parametrize("is_strict_throws", [False, True])
@pytest.mark.parametrize("should_check_deadlock", [False, True])
def test_tlc_agrees_with_python(path: Path, is_strict_throws: bool, should_check_deadlock: bool, tmp_path: Path):
    settings = {
        "is_strict_throws": is_strict_throws,
        "should_check_deadlock": should_check_deadlock,
        "max_states": 10_000,
    }
    model = load_model(path)
    direct = check(model, **settings)
    tlc = run_tlc(model, translate(model, **settings), is_strict_throws=is_strict_throws, workdir=tmp_path).result
    assert find_differences(model, direct, tlc) == []


def test_deposit_race_trace_comes_back_from_tlc(tmp_path: Path):
    model = load_model(ROOT.parent / "examples" / "deposit.py")
    settings = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 10_000}
    result = run_tlc(model, translate(model, **settings), is_strict_throws=False, workdir=tmp_path).result
    assert result.outcome is Outcome.INVARIANT
    assert [step.label for step in result.trace][1:] == [
        "read('alice')",
        "read('bob')",
        "write('alice')",
        "write('bob')",
    ]
    assert result.trace[-1].state["balance"] == 1


def test_failing_call_label_raises_the_error_tlc_reported(tmp_path: Path):
    """Regression (fuzz seed 1083): two bugs one step deep; the label must name the call that raises TLC's error."""
    model = load_model(ROOT / "models" / "two_bugs_same_depth.py")
    settings = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 10_000}
    result = run_tlc(model, translate(model, **settings), is_strict_throws=False, workdir=tmp_path).result
    assert result.outcome is Outcome.EXCEPTION
    error_class = result.message.split(":")[0]
    action_name = result.trace[-1].label.partition("(")[0]
    action = next(action for action in model.actions if action.name == action_name)
    arguments = next(
        arguments for arguments in action.argument_lists if action.label(arguments) == result.trace[-1].label
    )
    model.restore(result.trace[-2].state)
    with pytest.raises(Exception) as raised:
        action.call(arguments)
    assert type(raised.value).__name__ == error_class


def test_tlc_runs_from_the_callers_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A version manager's java shim resolves by working directory, so TLC must not run inside the temp dir."""

    calls = []
    real_popen = subprocess.Popen

    def recording_popen(*args, **kwargs):
        calls.append(kwargs)
        return real_popen(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", recording_popen)
    monkeypatch.setenv(CACHE_ENVIRONMENT_VARIABLE, "0")
    model = load_model(ROOT.parent / "examples" / "counter.py")
    settings = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 10_000}
    run_tlc(model, translate(model, **settings), is_strict_throws=False, workdir=tmp_path)
    assert "cwd" not in calls[0]


def test_a_check_leaves_no_folder_behind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Every check left the translation and the modules TLC unpacks in the system's temporary folder."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setenv(CACHE_ENVIRONMENT_VARIABLE, "0")
    # What a JVM not told otherwise would write to.
    monkeypatch.setattr(tlc_run, "JVM_OPTIONS", (*tlc_run.JVM_OPTIONS, f"-Djava.io.tmpdir={tmp_path}"))
    model = load_model(ROOT.parent / "examples" / "counter.py")
    settings = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 10_000}
    spec = translate(model, **settings)
    assert run_tlc(model, spec, is_strict_throws=False).result.outcome is Outcome.INVARIANT
    assert check_spec(spec).status is CheckStatus.INVARIANT_VIOLATION
    assert list(tmp_path.iterdir()) == []


def _deep_call_graph(depth: int) -> str:
    """Each function calls the next from three places, one of which runs: linear to run, 3^depth paths to walk."""
    functions = [f"def _f{depth}(x: int) -> int:\n    return x + 1\n"]
    for level in reversed(range(depth)):
        nxt = f"_f{level + 1}"
        functions.append(
            f"def _f{level}(x: int) -> int:\n    if x == 1:\n        return {nxt}(x)\n"
            f"    if x == 2:\n        return {nxt}(x) + 1\n    return {nxt}(x) + 2\n"
        )
    return (
        "n = 0\n\n\n"
        + "\n\n".join(functions)
        + "\n\ndef step() -> None:\n    global n\n    if n > 0:\n        return\n    n = _f0(0)\n"
        + "\n\ndef bounded() -> bool:\n    return n < 100\n"
    )


def test_a_deep_call_graph_starts_checking_at_once(tmp_path: Path):
    """Regression: TLC walked every call path before the initial state, so robotparser never started in 15 min."""
    path = tmp_path / "deep.py"
    path.write_text(_deep_call_graph(16))
    model = load_model(path)
    settings = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 1000}
    started = time.monotonic()
    tlc = run_tlc(model, translate(model, **settings), is_strict_throws=False, workdir=tmp_path / "tlc").result
    assert time.monotonic() - started < 30
    assert find_differences(model, check(model, **settings), tlc) == []


def test_a_call_chain_sixty_calls_deep_fits_tlcs_stack(tmp_path: Path):
    """Regression: TLC evaluates nested calls on the JVM thread stack; at its default 1 MB, 16 overflowed on CI."""
    path = tmp_path / "deep.py"
    path.write_text(_deep_call_graph(60))
    model = load_model(path)
    settings = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 1000}
    tlc = run_tlc(model, translate(model, **settings), is_strict_throws=False, workdir=tmp_path / "tlc").result
    assert find_differences(model, check(model, **settings), tlc) == []


WRITES_THROUGH_A_CALL = """
import asyncio

n = 0
data = 0


def _bump() -> None:
    global data
    data += 1


def poke() -> None:
    global n
    if n > 1:
        return
    n += 1
    _bump()


def together() -> bool:
    return data == n
{extra}"""
# An async action makes the whole model async; poke stays a plain step in it.
ASYNC_ACTION = """

async def idle() -> None:
    await asyncio.sleep(0)
"""


@pytest.mark.parametrize("extra", ["", ASYNC_ACTION], ids=["sync", "async"])
def test_a_step_keeps_what_a_function_it_calls_writes(extra: str, tmp_path: Path):
    """Regression: the fields a step writes were read off direct calls only, so a write inside _bump was lost."""
    path = tmp_path / "model.py"
    path.write_text(WRITES_THROUGH_A_CALL.format(extra=extra))
    model = load_model(path)
    settings = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 1000}
    tlc = run_tlc(model, translate(model, **settings), is_strict_throws=False, workdir=tmp_path / "tlc").result
    assert tlc.outcome is Outcome.PASSED
    assert find_differences(model, check(model, **settings), tlc) == []

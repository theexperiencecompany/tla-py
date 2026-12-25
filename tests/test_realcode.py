"""Real application code: awaited I/O against stand-ins, every call a place to interleave and a place to fail."""

import subprocess
import sys
import time
from pathlib import Path

import pytest

from tla_py.checker import check
from tla_py.cli import main
from tla_py.model import load_model
from tla_py.realcode import EnvironmentDeclarationError
from tla_py.replay import replay
from tla_py.tasks import ReplayDivergedError, UnkeyableValueError
from tla_py.verdict import Outcome, Result

REALCODE = Path(__file__).parent / "models" / "realcode"
TLA_PY = str(Path(sys.executable).parent / "tla-py")
SET_CLAIM = "redis SET dispatch:c1:t1 1 NX EX 600"


def run(name: str, **overrides: object) -> Result:
    settings: dict = {
        "is_strict_throws": False,
        "should_check_deadlock": False,
        "max_states": 50_000,
        "max_tasks": 2,
        "max_faults": 1,
        "max_clock_steps": 1,
    }
    settings.update(overrides)
    return check(load_model(REALCODE / f"{name}.py"), **settings)


def labels(result: Result) -> list[str]:
    # redis-py 5 sends SET's options as EX 600 NX, later releases as NX EX 600; the trace shows what it sent.
    return [step.label.replace("EX 600 NX", "NX EX 600") for step in result.trace]


def test_claim_stranded_by_a_timeout_after_the_write_is_the_shortest_trace():
    result = run("dispatch_strands_claim")
    assert result.outcome is Outcome.INVARIANT
    assert labels(result) == [
        "<Initial predicate>",
        f"deliver() [task 1]: waits on {SET_CLAIM}",
        f"I/O answers [task 1]: {SET_CLAIM} raised TimeoutError (injected, after the call ran)",
        "deliver() resumes [task 1]: the task ended with the injected TimeoutError",
    ]
    assert repr(result.trace[-1].state["redis"]) == "{'dispatch:c1:t1': '1' (ttl 600s)}"
    assert result.replay == "init 0; start deliver 0; settle 1 !2; resume 1"


def test_claim_stranded_by_a_failed_enqueue_when_the_claim_itself_cannot_fail():
    """With only a connection error that stops a call before it runs, the bug needs the later call to fail."""
    result = run("dispatch_strands_claim_enqueue")
    assert result.outcome is Outcome.INVARIANT
    assert labels(result)[1:] == [
        f"deliver() [task 1]: waits on {SET_CLAIM}",
        f"I/O answers [task 1]: {SET_CLAIM} -> True",
        "deliver() resumes [task 1]: waits on MemoryOutbox.enqueue('t1')",
        "I/O answers [task 1]: MemoryOutbox.enqueue('t1') raised ConnectionError (injected, before the call ran)",
        "deliver() resumes [task 1]: the task ended with the injected ConnectionError",
    ]


def test_dispatch_that_gives_the_claim_back_passes():
    result = run("dispatch_releases_claim")
    assert result.outcome is Outcome.PASSED
    assert result.distinct > 100


def test_without_faults_the_stranding_dispatch_passes():
    assert run("dispatch_strands_claim", max_faults=0).outcome is Outcome.PASSED


def test_a_claim_that_expires_lets_a_late_delivery_enqueue_again():
    result = run("dispatch_twice_after_ttl", max_faults=0)
    assert result.outcome is Outcome.INVARIANT
    assert "time passes to +600s" in labels(result)
    assert result.trace[-1].state["MemoryOutbox"] == {"jobs": ["t1", "t1"]}
    assert run("dispatch_twice_after_ttl", max_faults=0, max_clock_steps=0).outcome is Outcome.PASSED


def test_requests_of_two_tasks_are_answered_in_any_order():
    """The racy counter loses an update only when task 2's GET is answered before task 1's SET."""
    result = run("counter_racy", max_faults=0)
    assert result.outcome is Outcome.INVARIANT
    settles = [label for label in labels(result) if label.startswith("I/O answers")]
    assert settles[:3] == [
        "I/O answers [task 1]: redis GET n -> None",
        "I/O answers [task 2]: redis GET n -> None",
        "I/O answers [task 1]: redis SET n 1 -> True",
    ]


@pytest.mark.parametrize("max_faults", [0, 1])
def test_watch_multi_exec_retry_counts_every_increment(max_faults: int):
    assert run("counter_watched", max_faults=max_faults).outcome is Outcome.PASSED


def test_a_failed_sync_call_keeps_what_the_action_wrote_before_it():
    result = run("notify_partial_write")
    assert result.outcome is Outcome.INVARIANT
    assert labels(result)[1] == (
        "notify(): Mailer.send('ana') raised ConnectionError (injected, before the call ran); "
        "the call ended with ConnectionError"
    )
    assert result.trace[-1].state["marked"] == ["ana"]
    assert run("notify_partial_write", max_faults=0).outcome is Outcome.PASSED


def test_faults_raise_the_classes_the_model_names():
    result = run("custom_faults")
    assert result.outcome is Outcome.INVARIANT
    assert "raised RepositoryUnavailable (injected, before the call ran)" in labels(result)[2]


@pytest.mark.parametrize("skip_orders", [False, True])
def test_state_another_module_keeps_must_be_declared(skip_orders: bool):
    with pytest.raises(ReplayDivergedError, match=r"tla_py.state"):
        run("hidden_state_undeclared", skip_orders=skip_orders)
    assert run("hidden_state_declared").outcome is Outcome.PASSED


def test_a_task_holding_an_uncomparable_object_names_it():
    with pytest.raises(UnkeyableValueError, match=r"local guard in write \(unkeyable.py:13\)"):
        run("unkeyable")


def test_a_check_leaves_the_stand_ins_as_it_found_them():
    model = load_model(REALCODE / "dispatch_twice_after_ttl.py")
    check(model, is_strict_throws=False, should_check_deadlock=False, max_states=50_000, max_faults=0)
    server = model.module.redis.connection_pool.connection_kwargs["server"]
    assert not server.dbs[0]._dict
    assert model.module.outbox.jobs == []


def test_replaying_a_trace_reproduces_it_step_for_step():
    found = run("dispatch_strands_claim_enqueue")
    model = load_model(REALCODE / "dispatch_strands_claim_enqueue.py")
    again = replay(model, found.replay)
    assert again.outcome is Outcome.INVARIANT
    assert labels(again) == labels(found)
    assert [step.state for step in again.trace] == [step.state for step in found.trace]


def test_replaying_a_passing_schedule_reports_a_pass():
    model = load_model(REALCODE / "dispatch_releases_claim.py")
    result = replay(model, "init 0; start deliver 0; settle 1; resume 1; settle 1; resume 1")
    assert result.outcome is Outcome.PASSED
    assert result.trace[-1].state["MemoryOutbox"] == {"jobs": ["t1"]}


def test_cli_prints_a_replay_command_that_reproduces_the_trace():
    path = REALCODE / "dispatch_strands_claim.py"
    found = subprocess.run([TLA_PY, str(path)], capture_output=True, text=True)
    assert found.returncode == 12
    command = next(line for line in found.stdout.splitlines() if line.startswith("Replay it:"))
    schedule = command.split("--replay ", 1)[1].strip("'")
    again = subprocess.run([TLA_PY, str(path), "--replay", schedule], capture_output=True, text=True)
    assert again.returncode == 12
    assert "the task ended with the injected TimeoutError" in again.stdout


def test_a_finally_block_that_awaits_is_closed_with_its_replay():
    """Regression: close() gave up at the finally block's await, and the GC later ran `in_flight -= 1` live."""
    result = run("await_in_finally")
    assert result.outcome is Outcome.PASSED


def test_a_stand_in_that_polls_costs_no_real_time():
    """Regression: fakeredis 2.34 polls every 10ms for a reply, and a loaded machine stretched each poll."""
    started = time.monotonic()
    result = run("polling_stand_in", max_faults=0)
    assert result.outcome is Outcome.PASSED
    assert time.monotonic() - started < 5


def test_a_stand_in_that_never_answers_stops_the_check():
    started = time.monotonic()
    with pytest.raises(EnvironmentDeclarationError, match="virtual time"):
        run("stuck_stand_in")
    assert time.monotonic() - started < 5


def test_wait_for_on_an_environment_call_runs(tmp_path: Path):
    """Regression: under an environment, asyncio's own RuntimeError counted as an application raise, so the
    task ended silently and the check passed on a two-state space. Now wait_for runs, so the write is reached."""
    path = tmp_path / "wait_for_io.py"
    path.write_text(
        "import asyncio\n\nimport fakeredis\nimport tla_py as tla\n\n"
        "client = fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer())\n"
        "tla.environment(client)\nwritten = False\n\n\n"
        "@tla.max_calls(1)\nasync def write() -> None:\n    global written\n"
        "    await asyncio.wait_for(client.set('k', 1), 5)\n    written = True\n\n\n"
        "def written_implies_key() -> bool:\n    return not written or tla.peek(client.exists('k')) == 1\n"
    )
    result = check(load_model(path), is_strict_throws=False, should_check_deadlock=False, max_states=1000)
    assert result.outcome is Outcome.PASSED
    assert result.distinct > 2


def test_opaque_inside_an_action_is_refused(tmp_path: Path):
    """Regression: tla.opaque() in an action declared a new stand-in on every replay, so replays diverged."""
    path = tmp_path / "opaque_in_action.py"
    path.write_text(
        "import fakeredis\nimport tla_py as tla\n\n"
        "client = fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer())\ntla.environment(client)\n\n\n"
        "class Helper:\n    pass\n\n\n@tla.max_calls(2)\nasync def act() -> None:\n"
        "    helper = Helper()\n    tla.opaque(helper)\n    await client.set('k', 1)\n"
    )
    with pytest.raises(EnvironmentDeclarationError, match="module level"):
        check(load_model(path), is_strict_throws=False, should_check_deadlock=False, max_states=1000)


def test_clock_functions_imported_by_name_read_the_logical_clock(tmp_path: Path):
    """Regression: `from time import time` kept the real clock, so two replays stored different stamps."""
    path = tmp_path / "stamp.py"
    path.write_text(
        "from time import monotonic, time\n\nimport fakeredis\nimport tla_py as tla\n\n"
        "client = fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer())\ntla.environment(client)\n\n\n"
        "@tla.max_calls(1)\nasync def stamp() -> None:\n"
        "    await client.set('stamp', int(time() * 1000) + int(monotonic() * 1000))\n"
    )
    result = check(load_model(path), is_strict_throws=False, should_check_deadlock=False, max_states=1000)
    assert result.outcome is Outcome.PASSED


def test_a_second_file_reads_the_logical_clock_too(tmp_path: Path, capsys):
    """Regression: as many modules loaded as before read as nothing new, so the second file kept the real clock."""
    for folder in ("one", "two"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "stamp.py").write_text(
            "from time import monotonic, time\n\nimport tla_py as tla\n\nlast = 0.0\n\n\n"
            "@tla.max_calls(1)\nasync def stamp() -> None:\n    global last\n    last = time() + monotonic()\n"
        )
    with pytest.raises(SystemExit) as stopped:
        main([str(tmp_path / "one" / "stamp.py"), str(tmp_path / "two" / "stamp.py")])
    assert (stopped.value.code, capsys.readouterr().out.count("No error has been found")) == (0, 2)


def test_a_redis_script_cache_is_restored_between_replays(tmp_path: Path):
    """Regression: the first run of a schedule loaded the Lua script and every replay found it cached, so
    replaying took another path ("replaying a recorded schedule gave Applied.DISABLED")."""
    pytest.importorskip("lupa", reason="fakeredis runs Lua scripts with lupa")
    path = tmp_path / "lua.py"
    path.write_text(
        "import fakeredis\nimport tla_py as tla\n\n"
        "client = fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer())\ntla.environment(client)\n"
        "delete_if_equal = client.register_script(\n"
        "    \"if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end\"\n"
        ")\ntla.opaque(delete_if_equal)\n\n\n@tla.max_calls(1)\nasync def acquire_then_release() -> None:\n"
        "    await client.set('k', 'v', px=1000)\n    await delete_if_equal(keys=['k'], args=['v'], client=client)\n"
    )
    result = check(load_model(path), is_strict_throws=False, should_check_deadlock=False, max_states=1000)
    assert result.outcome is Outcome.PASSED

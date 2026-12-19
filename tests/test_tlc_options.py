"""TLC's options are picked out of tla-py's arguments, and a Python model takes only those that keep the cross-check."""

import pytest

from tla_py.tlc_options import TlcOption, TlcOptionError, for_python_model, split_tlc_options


def test_options_and_their_values_come_out_before_or_after_the_files():
    options, rest = split_tlc_options(
        ["-workers", "4", "a.py", "-simulate", "num=2", "--strict-throws", "-deadlock", "Spec.tla", "-dump", "dot", "g"]
    )
    assert options == [
        TlcOption("-workers", ("4",)),
        TlcOption("-simulate", ("num=2",)),
        TlcOption("-deadlock"),
        TlcOption("-dump", ("dot", "g")),
    ]
    assert rest == ["a.py", "--strict-throws", "Spec.tla"]


def test_optional_values_are_taken_only_when_they_fit():
    options, rest = split_tlc_options(["-simulate", "Spec.tla", "-dump", "states", "-dumpTrace", "json", "t.json"])
    assert options == [
        TlcOption("-simulate"),
        TlcOption("-dump", ("states",)),
        TlcOption("-dumpTrace", ("json", "t.json")),
    ]
    assert rest == ["Spec.tla"]


@pytest.mark.parametrize("arguments", [["-workers"], ["-config", "-deadlock"], ["-dump"], ["-dumpTrace", "json"]])
def test_a_missing_value_fails_loud(arguments: list[str]):
    with pytest.raises(TlcOptionError):
        split_tlc_options(arguments)


def test_a_python_model_passes_on_options_that_keep_the_cross_check():
    options, _ = split_tlc_options(["-workers", "3", "-seed", "7", "-maxSetSize", "10", "-nowarning"])
    settings = for_python_model(options, should_check_deadlock=False)
    assert settings.workers == 3
    assert settings.arguments == ("-seed", "7", "-maxSetSize", "10")
    assert not settings.is_single_run


def test_a_simulation_runs_one_tlc_and_is_marked():
    options, _ = split_tlc_options(["-simulate", "num=5", "-depth", "20"])
    settings = for_python_model(options, should_check_deadlock=False)
    assert settings.is_simulation and settings.is_single_run
    assert settings.arguments == ("-simulate", "num=5", "-depth", "20")


def test_options_that_write_files_run_one_tlc():
    options, _ = split_tlc_options(["-dump", "states"])
    assert for_python_model(options, should_check_deadlock=False).is_single_run


@pytest.mark.parametrize("name", ["-inv", "-config", "-postCondition", "-dfid", "-tool", "-difftrace", "-continue"])
def test_options_about_the_generated_tla_are_refused_with_the_reason(name: str):
    with pytest.raises(TlcOptionError, match=f"{name} doesn't apply to a Python model: .*--emit-tla"):
        for_python_model([TlcOption(name, ("x",))], should_check_deadlock=False)


def test_deadlock_options_that_contradict_fail_loud():
    with pytest.raises(TlcOptionError, match="turns deadlock checking off"):
        for_python_model([TlcOption("-deadlock")], should_check_deadlock=True)
    assert for_python_model([TlcOption("-deadlock")], should_check_deadlock=False).arguments == ()


def test_workers_take_a_count_or_auto():
    assert for_python_model([TlcOption("-workers", ("auto",))], should_check_deadlock=False).workers >= 1
    with pytest.raises(TlcOptionError, match="positive count"):
        for_python_model([TlcOption("-workers", ("0",))], should_check_deadlock=False)

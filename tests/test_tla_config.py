"""TLC configurations read into ModelConfig and written back."""

from pathlib import Path

import pytest

from tla_py import ModelConfig, ModelValue, parse_config
from tla_py.tla_config import ConfigError

SPECS = Path(__file__).parent / "specs"


def test_the_counter_config_reads_as_tla_ts_documents():
    config = parse_config((SPECS / "Counter.cfg").read_text())
    assert config.init == "Init"
    assert config.next == "Next"
    assert config.invariants == ["Small"]
    assert config.constants == {"Limit": 3}
    assert config.check_deadlock is None


def test_every_section_reads_and_writes_back_unchanged():
    source = """\\* a line comment
SPECIFICATION Spec (* a block
comment *)
CONSTANTS Limit = 3 Procs = {p1, p2} Name = "x"
  Max <- [Other] Bound
INVARIANTS Small TypeOK
PROPERTY Live
CONSTRAINT Bounded ACTION_CONSTRAINT Step
SYMMETRY Perms VIEW View ALIAS Shown POSTCONDITION Done
CHECK_DEADLOCK FALSE
"""
    config = parse_config(source)
    assert config == ModelConfig(
        specification="Spec",
        invariants=["Small", "TypeOK"],
        properties=["Live"],
        constraints=["Bounded"],
        action_constraints=["Step"],
        postconditions=["Done"],
        constants={"Limit": 3, "Procs": frozenset({ModelValue("p1"), ModelValue("p2")}), "Name": "x"},
        substitutions={"Max": "[Other] Bound"},
        symmetry="Perms",
        view="View",
        alias="Shown",
        check_deadlock=False,
    )
    assert parse_config(config.to_text()) == config


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("Init", "starts with 'Init'"),
        ("INIT", "INIT takes one name"),
        ("CHECK_DEADLOCK maybe", "TRUE or FALSE"),
        ("CONSTANT Limit", "Name = value"),
        ("CONSTANT Limit =", "has no value"),
    ],
)
def test_a_broken_config_fails_loud(source: str, message: str):
    with pytest.raises(ConfigError, match=message):
        parse_config(source)

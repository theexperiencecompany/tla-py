"""The Python API: compile a model, check it with TLC, and parse modules with SANY."""

from pathlib import Path

import pytest

import tla_py
from tla_py import CheckStatus, TlaParseError, check, compile, format_value, parse_module

ROOT = Path(__file__).parent
EXAMPLES = ROOT.parent / "examples"


def test_compile_then_check_finds_the_counter_bug_as_tla_ts_documents():
    spec = compile(EXAMPLES / "counter.py")
    assert spec.name == "TlaPyModel"
    assert "INVARIANT Inv_small" in spec.config
    result = check(spec)
    assert result.status is CheckStatus.INVARIANT_VIOLATION
    assert result.violation is not None
    assert result.violation.name == "small"
    trace = result.violation.trace
    assert [step.action for step in trace] == [None, "increment", "increment", "increment"]
    assert [format_value(step.state["count"]) for step in trace] == ["0", "1", "2", "3"]
    assert (result.generated_states, result.distinct_states, result.depth) == (4, 4, 4)


def test_a_compiled_model_that_passes_checks_clean():
    result = check(compile(ROOT / "models" / "deposit_fixed.py"))
    assert result.status is CheckStatus.SUCCESS
    assert result.violation is None


def test_parse_module_reads_what_sany_reads():
    module = parse_module((ROOT / "specs" / "Counter.tla").read_text())
    assert module.name == "Counter"
    assert module.extends == ("Naturals",)
    assert module.constants == ("Limit",)
    assert module.variables == ("count",)
    assert [(definition.name, definition.line) for definition in module.definitions] == [
        ("Init", 8),
        ("Increment", 10),
        ("Next", 12),
        ("Small", 14),
    ]


def test_parse_module_counts_theorems_and_assumptions():
    source = "---- MODULE Facts ----\nEXTENDS Naturals\nCONSTANT N\nASSUME N > 0\n"
    module = parse_module(source + "THEOREM 1 + 1 = 2\nTHEOREM 2 + 2 = 4\n====\n")
    assert (module.theorem_count, module.assumption_count) == (2, 1)


def test_parse_module_finds_extended_modules_on_the_search_path(tmp_path: Path):
    (tmp_path / "Base.tla").write_text("---- MODULE Base ----\nLimit == 3\n====\n")
    module = parse_module("---- MODULE Top ----\nEXTENDS Base\nUnder == Limit\n====\n", search_path=[tmp_path])
    assert module.extends == ("Base",)
    assert [definition.name for definition in module.definitions] == ["Under"]


def test_parse_module_fails_loud_with_sanys_message():
    with pytest.raises(TlaParseError, match="Parse Error"):
        parse_module("---- MODULE Bad ----\nVARIABLE x\nInit == x = \n====\n")


def test_the_six_functions_are_exported():
    for name in ("compile", "check", "prove", "parse_module", "parse_config", "format_value"):
        assert callable(getattr(tla_py, name))

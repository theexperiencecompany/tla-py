"""Built-in and library calls: argument binding, what tla-py refuses, and agreement with CPython under TLC."""

import ast
import textwrap
from pathlib import Path

import pytest

from tests.conformance import run
from tests.conformance_cases import (
    BUILT_PATTERN_CASES,
    BUILT_PATTERN_GAPS,
    BYTES_CASES,
    CASES,
    CONTROL_CASES,
    WIDE_CASES,
)
from tla_py.library import BindingError, bind, signature
from tla_py.model import load_model
from tla_py.translate import explain, runtime_modules, translate

SETTINGS = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 1000}
# Every seventh case keeps the suite to one TLC run a chunk; tests.conformance runs them all.
SAMPLE = CASES[::7]


def _call(source: str) -> ast.Call:
    node = ast.parse(source, mode="eval").body
    assert isinstance(node, ast.Call)
    return node


def test_signature_binds_positional_keyword_and_omitted_parameters():
    callee = signature("sep=, maxsplit=", "")
    bound = {param.name: argument for param, argument in bind(callee, _call("s.split(',', maxsplit=1)"))}
    assert isinstance(bound["sep"], ast.Constant) and bound["sep"].value == ","
    assert isinstance(bound["maxsplit"], ast.Constant) and bound["maxsplit"].value == 1


@pytest.mark.parametrize(
    "source",
    [
        "s.strip(chars=' ')",  # strip's parameter is positional-only
        "s.strip(' ', ' ')",
        "s.split(*parts)",
        "s.split(sep=',', sep=';')",
        "sorted(xs, lambda x: x)",  # key is keyword-only
    ],
)
def test_signature_rejects_calls_python_rejects(source: str):
    spec = {"strip": "chars=, /", "split": "sep=, maxsplit=", "sorted": "iterable, /, *, key=, reverse="}
    call = _call(source)
    name = call.func.attr if isinstance(call.func, ast.Attribute) else call.func.id  # type: ignore[union-attr]
    with pytest.raises(BindingError):
        bind(signature(spec[name], ""), call)


def _explain(tmp_path: Path, body: str, *, pyproject: str = "") -> dict[str, str | None]:
    if pyproject:
        (tmp_path / "pyproject.toml").write_text(pyproject)
    path = tmp_path / "model.py"
    path.write_text(textwrap.dedent(body))
    return explain(load_model(path))


def test_logging_calls_translate_and_change_nothing(tmp_path: Path):
    reasons = _explain(
        tmp_path,
        """
        import logging

        logger = logging.getLogger(__name__)
        count = 0


        def bump() -> None:
            global count
            logger.info("bumping %s", count, exc_info=False)
            count = (count + 1) % 3
        """,
    )
    assert reasons == {"bump": None}


@pytest.mark.parametrize(
    ("call", "reason"),
    [
        ("logger.info('x', extra={'a': 1})", "logging keywords"),
        ("logger.addHandler(None)", "logger method .addHandler"),
        ("pairs = enumerate([1])", "consumed at once"),
        ("flag = isinstance(count, int | str)", "isinstance against"),
        ("words = 'a b'.split(*['x'])", "*args"),
    ],
)
def test_calls_without_exact_semantics_are_refused(tmp_path: Path, call: str, reason: str):
    reasons = _explain(
        tmp_path,
        f"""
        import logging

        logger = logging.getLogger(__name__)
        count = 0


        def step() -> None:
            global count
            {call}
            count = 1
        """,
    )
    assert reasons["step"] is not None and reason in reasons["step"]


DECLARED_LOGGER = """
from recorders import Recorder

recorder = Recorder()
count = 0


def step() -> None:
    global count
    recorder.note("stepping", at=count)
    count = 1
"""


def test_a_project_declares_its_own_calls_free_of_effects(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    (tmp_path / "recorders.py").write_text(
        "import sys\n\n\nclass Recorder:\n    def note(self, message: str, **fields: object) -> None:\n"
        "        sys.stderr.write(message)\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    (tmp_path / "model.py").write_text(DECLARED_LOGGER)
    undeclared = translate(load_model(tmp_path / "model.py"), **SETTINGS).module
    assert 'Gap("the library method .note")' in undeclared.split("F_step(e) ==")[1]
    (tmp_path / "pyproject.toml").write_text('[tool.tla-py.no-effect]\n"recorders.Recorder" = ["note"]\n')
    declared = translate(load_model(tmp_path / "model.py"), **SETTINGS).module
    assert "the library method .note" not in declared.split("F_step(e) ==")[1]


def test_builtin_calls_agree_with_cpython(tmp_path: Path):
    outcomes = run(SAMPLE, tmp_path)
    wrong = [outcome for outcome in outcomes if outcome.verdict not in ("agree", "gap", "refused")]
    assert wrong == []


def test_every_ascii_control_character_is_a_str_a_model_holds(tmp_path: Path):
    """Regression: a str holding \\x00 or \\x1c stopped the translation, so urlsplit's constants couldn't load."""
    outcomes = run(CONTROL_CASES, tmp_path)
    assert [outcome for outcome in outcomes if outcome.verdict != "agree"] == []


def test_bytes_values_and_methods_agree_with_cpython(tmp_path: Path):
    """Regression: a bytes literal stopped the translation, so quote() and normpath() couldn't translate."""
    outcomes = run(BYTES_CASES, tmp_path)
    assert [outcome for outcome in outcomes if outcome.verdict != "agree"] == []


def test_a_pattern_built_at_run_time_matches_as_cpython_compiles_it(tmp_path: Path):
    """Regression: textwrap.dedent's re.sub('(?m)^' + margin, ...) stopped the translation."""
    outcomes = run(BUILT_PATTERN_CASES, tmp_path)
    assert [outcome for outcome in outcomes if outcome.verdict != "agree"] == []
    assert {outcome.verdict for outcome in run(BUILT_PATTERN_GAPS, tmp_path / "gaps")} == {"gap"}


def test_a_character_past_ascii_the_program_holds_behaves_as_cpython_says(tmp_path: Path):
    """Regression: tinycss2's css.replace("\\0", "\\uFFFD") stopped every tinycss2 model at its first line."""
    outcomes = run(WIDE_CASES, tmp_path)
    assert [outcome for outcome in outcomes if outcome.verdict != "agree"] == []


def test_conformance_reports_a_planted_runtime_bug(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """The harness must be able to fail: break str.upper in the runtime and the upper() cases go red."""
    runtime = Path(__file__).parent.parent / "src" / "tla_py" / "runtime" / "PyLib.tla"
    planted = runtime.read_text().replace("CharOf(OrdTab[c] - 32)", "CharOf(OrdTab[c] - 31)")
    assert planted != runtime.read_text()

    planted_modules = {**runtime_modules(), "PyLib": planted}
    monkeypatch.setattr("tests.conformance.runtime_modules", lambda _alphabet: planted_modules)
    outcomes = run(["'ab'.upper()", "'ab'.lower()"], tmp_path)
    assert [outcome.verdict for outcome in outcomes] == ["mismatch", "agree"]


def test_translation_error_names_the_line(tmp_path: Path):
    reasons = _explain(tmp_path, "count = 0\n\n\ndef step() -> None:\n    global count\n    count = 'a'.expandtabs()\n")
    assert reasons["step"] == "tla-py can't translate the method .expandtabs (line 6)"


def test_explain_does_not_count_a_call_that_stops_at_run_time(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Regression: a call to a library class's method translated to a stop at run time, and --explain still
    counted the function as checkable."""
    (tmp_path / "recorders.py").write_text(
        "import sys\n\n\nclass Recorder:\n    def note(self, message: str, **fields: object) -> None:\n"
        "        sys.stderr.write(message)\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    reasons = _explain(tmp_path, DECLARED_LOGGER)
    assert reasons["step"] is not None
    assert "library method .note of Recorder is not translated" in reasons["step"]

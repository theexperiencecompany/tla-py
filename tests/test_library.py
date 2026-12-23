"""Built-in and library calls: argument binding, what tla-py refuses, and agreement with CPython under TLC."""

import ast
import re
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
    FLOAT_TEXT_CASES,
    FLOAT_TEXT_GAPS,
    WIDE_CASES,
)
from tla_py.checker import check
from tla_py.crosscheck import find_differences
from tla_py.library import BindingError, bind, signature
from tla_py.model import load_model
from tla_py.tlc import run_tlc
from tla_py.translate import explain, runtime_modules, translate
from tla_py.verdict import Outcome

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


def test_ints_format_in_base_16_8_and_2(tmp_path: Path):
    """Regression (urllib.parse.quote, robotparser's bug pages): the format spec '02X' stopped the translation."""
    values = [0, 10, 255, -4097, True, "ab", None]
    specs = ["x", "X", "02X", "o", ">6b", "08b", "+x", ",x", "_x"]
    cases = [f"f'{{ {value!r} :{spec}}}'" for value in values for spec in specs]
    outcomes = run(cases, tmp_path)
    assert [outcome for outcome in outcomes if outcome.verdict not in ("agree", "gap")] == []
    assert sum(outcome.verdict == "agree" for outcome in outcomes) >= len(cases) - len(values)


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


def test_float_of_a_str_parses_and_fails_as_cpython_does(tmp_path: Path):
    """Regression: float() of any str was a gap, so tinycss2's float(repr) stopped every number token."""
    outcomes = run(FLOAT_TEXT_CASES, tmp_path)
    assert [outcome for outcome in outcomes if outcome.verdict != "agree"] == []
    assert {outcome.verdict for outcome in run(FLOAT_TEXT_GAPS, tmp_path / "gaps")} == {"gap"}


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


def test_a_pattern_method_starts_at_pos_and_stops_at_endpos(tmp_path: Path):
    """Regression (tinycss2's tokenizer): NUMBER.match(css, pos) ignored pos and matched at the start."""
    source = tmp_path / "positions.py"
    source.write_text(
        "import re\n\nNUMBER = re.compile(r'[0-9]+')\nSTART = re.compile(r'^a')\nEND = re.compile(r'b$')\n"
        "seen = ''\n\n\ndef scan() -> None:\n    global seen\n    if seen:\n        return\n"
        "    text = 'ab12cb'\n    found = NUMBER.match(text, 2)\n"
        "    parts = [str(found.end()) if found else '-', 'y' if NUMBER.match(text, 1) else 'n',\n"
        "             'y' if START.match('aa', 1) else 'n', 'y' if END.search(text, 0, 2) else 'n',\n"
        "             str(NUMBER.search(text, pos=3).group()), 'y' if NUMBER.fullmatch(text, 2, 4) else 'n',\n"
        "             'y' if NUMBER.match(text, -9) else 'n', 'y' if NUMBER.search(text, 9) else 'n']\n"
        "    seen = ''.join(parts)\n\n\ndef unchanged() -> bool:\n    return seen in ('', '4nnyx')\n"
    )
    model = load_model(source)
    direct = check(model, **SETTINGS)
    tlc = run_tlc(model, translate(model, **SETTINGS), is_strict_throws=False, workdir=tmp_path / "tlc").result
    assert find_differences(model, direct, tlc) == []
    assert direct.outcome is Outcome.INVARIANT


SUB_BY_FUNCTION = """
import re
from typing import Literal

DIGITS = re.compile(r"[0-9]")
seen = ""


def _bracket(match: re.Match) -> str:
    return "<" + match.group() + ">"


def rewrite(text: Literal["a1b2", "x", "12"], how: Literal[0, 1, 2]) -> None:
    global seen
    if how == 0:
        seen = DIGITS.sub(_bracket, text)
    elif how == 1:
        seen = DIGITS.sub(lambda m: m.group() * 2, text, 1)
    else:
        seen = DIGITS.sub(lambda m: None, text)


def unchanged() -> bool:
    return seen != "<1><2>"
"""


def test_a_function_as_the_replacement_runs_on_each_match(tmp_path: Path):
    """Regression (tinycss2's serializer): pattern.sub(function, text) stopped the check as a gap."""
    source = tmp_path / "sub.py"
    source.write_text(SUB_BY_FUNCTION)
    model = load_model(source)
    direct = check(model, **SETTINGS)
    tlc = run_tlc(model, translate(model, **SETTINGS), is_strict_throws=False, workdir=tmp_path / "tlc").result
    assert find_differences(model, direct, tlc) == []
    assert direct.outcome is tlc.outcome is Outcome.INVARIANT
    assert tlc.trace[-1].state["seen"] == "<1><2>"
    source.write_text(SUB_BY_FUNCTION.replace('return seen != "<1><2>"', "return True"))
    model = load_model(source)
    direct = check(model, **SETTINGS)
    tlc = run_tlc(model, translate(model, **SETTINGS), is_strict_throws=False, workdir=tmp_path / "tlc2").result
    assert direct.outcome is tlc.outcome is Outcome.PASSED
    assert direct.distinct == tlc.distinct


def test_a_replacement_function_that_returns_no_str_raises_type_error(tmp_path: Path):
    source = tmp_path / "sub.py"
    source.write_text(
        SUB_BY_FUNCTION.replace("lambda m: None", "lambda m: len(m.group())").replace(
            'return seen != "<1><2>"', "return True"
        )
    )
    model = load_model(source)
    direct = check(model, **SETTINGS)
    tlc = run_tlc(model, translate(model, **SETTINGS), is_strict_throws=False, workdir=tmp_path / "tlc").result
    assert find_differences(model, direct, tlc) == []
    assert tlc.outcome is Outcome.EXCEPTION
    assert re.search(r"TypeError: sequence item \d: expected str instance, int found", tlc.message)


def test_a_negative_count_makes_re_sub_replace_nothing(tmp_path: Path):
    """Regression: re.sub(..., count=-1) replaced every match, as count=0 does; CPython replaces none."""
    source = tmp_path / "negative.py"
    source.write_text(
        "import re\n\nDIGIT = re.compile('[0-9]')\nseen = ''\n\n\ndef go() -> None:\n    global seen\n"
        "    seen = re.sub('[0-9]', 'x', 'a1b2', count=-1) + DIGIT.sub(lambda m: 'y', 'c3', -2)\n"
        "\n\ndef same() -> bool:\n    return seen in ('', 'a1b2c3')\n"
    )
    model = load_model(source)
    direct = check(model, **SETTINGS)
    tlc = run_tlc(model, translate(model, **SETTINGS), is_strict_throws=False, workdir=tmp_path / "tlc").result
    assert find_differences(model, direct, tlc) == []
    assert direct.outcome is tlc.outcome is Outcome.PASSED


def test_a_str_replacement_chosen_at_run_time_translates_beside_function_values(tmp_path: Path):
    """Regression (props fuzz seed 310031): re.sub with a non-literal replacement dispatched over every function
    value, and one taking no argument stopped the translation; a callee the value may never be stops only if run."""
    source = tmp_path / "sub.py"
    source.write_text(
        "import re\n\nimport tla_py as tla\n\nflag = False\ntext = 'aa'\n\n\n"
        "def go(v: bool) -> None:\n    global flag, text\n    flag = not flag\n"
        "    text = re.sub('a+', 'b' if v else '', text)\n\n\n"
        "def _calm() -> bool:\n    return not flag\n\n\n"
        "@tla.leads_to(_calm)\ndef stirred() -> bool:\n    return flag\n"
    )
    model = load_model(source)
    direct = check(model, **SETTINGS)
    tlc = run_tlc(model, translate(model, **SETTINGS), is_strict_throws=False, workdir=tmp_path / "tlc").result
    assert find_differences(model, direct, tlc) == []


def test_an_invariant_may_call_pattern_sub_with_a_function(tmp_path: Path):
    """Regression: the replacement was bound with EXCEPT on the env, which an invariant's state record lacks."""
    source = tmp_path / "sub.py"
    source.write_text(
        SUB_BY_FUNCTION.replace('return seen != "<1><2>"', "return DIGITS.sub(_bracket, seen) != '<<1>><<2>>'")
    )
    model = load_model(source)
    direct = check(model, **SETTINGS)
    tlc = run_tlc(model, translate(model, **SETTINGS), is_strict_throws=False, workdir=tmp_path / "tlc").result
    assert find_differences(model, direct, tlc) == []
    assert direct.outcome is tlc.outcome is Outcome.INVARIANT


STARRED_CALLS = """
from typing import Literal


class Error:
    def __init__(self, line: int, kind: str, message: str = "") -> None:
        self.line = line
        self.kind = kind
        self.message = message


def _total(first: int, *rest: int) -> int:
    return first + sum(rest)


def _pair(a: int, b: int = 5) -> int:
    return a * 10 + b


seen = 0
kind = ""


def go(n: Literal[1, 2, 3]) -> None:
    global seen, kind
    parts = (n, 2, 3)[:n]
    seen = _total(*parts) + _pair(*parts[:2])
    kind = Error(n, *("eof", "message")[: n - 1]).kind if n > 1 else ""


def small() -> bool:
    return seen < 40
"""


def test_a_starred_argument_fills_the_parameters_left_as_the_call_runs(tmp_path: Path):
    """Regression (tinycss2's tokenizer): ParseError(line, column, *error) stopped the translation."""
    source = tmp_path / "starred.py"
    source.write_text(STARRED_CALLS)
    model = load_model(source)
    direct = check(model, **SETTINGS)
    tlc = run_tlc(model, translate(model, **SETTINGS), is_strict_throws=False, workdir=tmp_path / "tlc").result
    assert find_differences(model, direct, tlc) == []
    assert direct.outcome is tlc.outcome is Outcome.INVARIANT
    source.write_text(STARRED_CALLS.replace("_pair(*parts[:2])", "_pair(*parts)").replace("seen < 40", "True"))
    model = load_model(source)
    direct = check(model, **SETTINGS)
    tlc = run_tlc(model, translate(model, **SETTINGS), is_strict_throws=False, workdir=tmp_path / "tlc2").result
    assert find_differences(model, direct, tlc) == []
    assert direct.outcome is tlc.outcome is Outcome.EXCEPTION
    assert "TypeError" in tlc.message

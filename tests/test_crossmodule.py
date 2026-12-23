"""Functions a model imports from other modules are translated from their own source."""

import textwrap
from pathlib import Path

import pytest

from tla_py.checker import check
from tla_py.crosscheck import find_differences
from tla_py.model import load_model
from tla_py.tlc import run_tlc
from tla_py.translate import explain, translate
from tla_py.verdict import Outcome

SETTINGS = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 1000}


def _model(tmp_path: Path, source: str) -> Path:
    path = tmp_path / "model.py"
    path.write_text(textwrap.dedent(source))
    return path


def _agrees(path: Path, workdir: Path) -> None:
    model = load_model(path)
    tlc = run_tlc(model, translate(model, **SETTINGS), is_strict_throws=False, workdir=workdir).result
    assert find_differences(model, check(model, **SETTINGS), tlc) == []


def test_a_standard_library_function_is_translated_from_its_source(tmp_path: Path):
    """Regression: html.escape stopped the translation as "imported from html, and is checked there"."""
    path = _model(
        tmp_path,
        """
        import html
        from typing import Literal

        shown = ""


        def render(text: Literal["a<b", "x & 'y'", ""]) -> None:
            global shown
            shown = html.escape(text)


        def escaped() -> bool:
            return "<" not in shown and "'" not in shown
        """,
    )
    assert explain(load_model(path)) == {"render": None, "escaped": None}
    _agrees(path, tmp_path / "tlc")


def test_a_library_function_refused_on_one_branch_stops_only_there(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    (tmp_path / "helpers.py").write_text(
        "CACHE = None\n\n\ndef slow():\n    global CACHE\n    CACHE = 1\n    return 'z'\n\n\n"
        "def pick(x):\n    return x.upper() if x != 'z' else slow()\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    path = _model(
        tmp_path,
        """
        from typing import Literal

        from helpers import pick

        last = ""


        def choose(x: Literal["a", "b"]) -> None:
            global last
            last = pick(x)


        def upper() -> bool:
            return last in ("", "A", "B")
        """,
    )
    reasons = explain(load_model(path))
    assert reasons["choose"] == "in helpers.slow: it changes a module global"
    _agrees(path, tmp_path / "tlc")


def test_a_c_function_is_translated_from_the_pure_python_version_its_module_falls_back_to(tmp_path: Path):
    """Regression: posixpath.normpath is posix._path_normpath, C, so the translation stopped at it."""
    path = _model(
        tmp_path,
        """
        import posixpath
        from os.path import normpath
        from typing import Literal

        out = ""


        def act(text: Literal["a//b", "a/./b/..", "/../x", "", "//x/"]) -> None:
            global out
            out = normpath(text) + "|" + posixpath.normpath(text + "/.")


        def no_double_slash() -> bool:
            return "//" not in out
        """,
    )
    assert explain(load_model(path)) == {"act": None, "no_double_slash": None}
    _agrees(path, tmp_path / "tlc")


def test_textwrap_dedent_translates_its_module_patterns_and_the_one_it_builds(tmp_path: Path):
    """Regression: dedent's re.sub(r"(?m)^" + margin, "", text) stopped the translation."""
    path = _model(
        tmp_path,
        """
        from textwrap import dedent
        from typing import Literal

        out = ""


        def act(text: Literal["  a\\n  b", "  a\\n    b", "\\ta\\n\\tb\\n", " \\n a", "a"]) -> None:
            global out
            out = dedent(text)


        def flush_left() -> bool:
            return not out.startswith((" ", "\\t"))
        """,
    )
    assert explain(load_model(path)) == {"act": None, "flush_left": None}
    _agrees(path, tmp_path / "tlc")


def test_a_class_from_another_module_is_translated_from_its_class_statement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Regression: a model calling a library class stopped as "a class from another module, not translated yet"."""
    (tmp_path / "shapes.py").write_text(
        textwrap.dedent(
            """
            SEPARATOR = ","


            class Reader:
                def __init__(self, text):
                    self.text = text
                    self.pos = 0

                def at_end(self):
                    return self.pos >= len(self.text)


            class Fields(Reader):
                def take(self):
                    start = self.pos
                    while not self.at_end() and self.text[self.pos] != SEPARATOR:
                        self.pos += 1
                    field = self.text[start : self.pos]
                    self.pos += 1
                    return field

                def all(self):
                    out = []
                    while not self.at_end():
                        out.append(self.take())
                    return out
            """
        )
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    path = _model(
        tmp_path,
        """
        from typing import Literal

        from shapes import Fields

        fields: list[str] = []


        def read(text: Literal["a,b", "a,,b", ",", ""]) -> None:
            global fields
            fields = Fields(text).all()


        def no_empty_field() -> bool:
            return "" not in fields
        """,
    )
    assert explain(load_model(path)) == {"read": None, "no_empty_field": None}
    _agrees(path, tmp_path / "tlc")


def test_a_library_dict_subclass_runs_its_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A dict subclass a library defines is a dict that keeps its class, so d[k] runs its __missing__."""
    (tmp_path / "tables.py").write_text("class Table(dict):\n    def __missing__(self, key):\n        return 1\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    path = _model(
        tmp_path,
        """
        from tables import Table

        total = 0


        def count() -> None:
            global total
            table = Table()
            total = table["a"]


        def total_is_zero() -> bool:
            return total == 0
        """,
    )
    model = load_model(path)
    tlc = run_tlc(model, translate(model, **SETTINGS), is_strict_throws=False, workdir=tmp_path / "tlc").result
    assert tlc.outcome is Outcome.INVARIANT
    assert find_differences(model, check(model, **SETTINGS), tlc) == []


def test_a_library_dict_subclass_with_methods_of_its_own_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A dict subclass's own methods aren't translated: refused, naming them, never mistranslated."""
    (tmp_path / "tables.py").write_text("class Table(dict):\n    def size(self):\n        return len(self)\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    path = _model(
        tmp_path,
        """
        from tables import Table

        total = 0


        def count() -> None:
            global total
            total = Table().size()
        """,
    )
    assert "tla-py can't translate the method .size" in (explain(load_model(path))["count"] or "")


def test_explain_names_library_code_as_the_library_names_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Regression: a reason quoted tla-py's grafted names (__tlapy_noisy_warnings.warn), not the library's."""
    (tmp_path / "noisy.py").write_text("import warnings\n\n\ndef shout(x):\n    warnings.warn(x)\n    return x\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    path = _model(
        tmp_path,
        """
        from noisy import shout

        said = ""


        def say() -> None:
            global said
            said = shout("a")
        """,
    )
    reason = explain(load_model(path))["say"] or ""
    assert "the call to noisy.warnings.warn" in reason
    assert "__tlapy" not in reason


def test_a_library_raises_its_own_exception_class_and_stops_only_at_a_statement_it_cant_translate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Regression: raise ParseError(...) of a library's own class, and one untranslatable line, refused it all."""
    (tmp_path / "dates.py").write_text(
        textwrap.dedent(
            """
            class ParseError(ValueError):
                \"\"\"A date that doesn't parse.\"\"\"


            def parse(text):
                if text == "":
                    raise ParseError("empty")
                if text == "now":
                    return eval("1")
                return len(text)
            """
        )
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    path = _model(
        tmp_path,
        """
        from typing import Literal

        import dates

        status = "ok"


        def read(text: Literal["", "ab"]) -> None:
            global status
            try:
                status = str(dates.parse(text))
            except dates.ParseError:
                status = "rejected"


        def known() -> bool:
            return status in ("ok", "rejected", "2")
        """,
    )
    assert "in dates.parse" in (explain(load_model(path))["read"] or "")
    _agrees(path, tmp_path / "tlc")


def test_a_library_cache_filled_in_when_none_is_computed_on_each_call(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Regression: urllib.parse._unquote_impl's lazy _hextobyte table refused it as "it changes a module global"."""
    (tmp_path / "caches.py").write_text(
        "_TABLE = None\n\n\ndef lookup(key):\n    global _TABLE\n    if _TABLE is None:\n"
        "        _TABLE = {c: ord(c) for c in 'abc'}\n    return _TABLE.get(key, 0)\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    path = _model(
        tmp_path,
        """
        from typing import Literal

        from caches import lookup

        code = 0


        def read(key: Literal["a", "z"]) -> None:
            global code
            code = lookup(key)


        def known() -> bool:
            return code in (0, 97)
        """,
    )
    assert explain(load_model(path)) == {"read": None, "known": None}
    _agrees(path, tmp_path / "tlc")


def test_an_int_past_tlcs_range_stops_only_the_library_line_that_holds_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Regression: ipaddress's 2**32 - 1 reached TLC, which stopped without a verdict instead of naming it."""
    (tmp_path / "limits.py").write_text(
        "LIMIT = 2**32 - 1\n\n\ndef clamp(x):\n    if x > 5:\n        return LIMIT\n    return x\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    path = _model(
        tmp_path,
        """
        from typing import Literal

        from limits import clamp

        value = 0


        def set_value(x: Literal[1, 2]) -> None:
            global value
            value = clamp(x)


        def small() -> bool:
            return value < 3
        """,
    )
    assert "past TLC's 32-bit integers" in (explain(load_model(path))["set_value"] or "")
    _agrees(path, tmp_path / "tlc")


@pytest.mark.parametrize(
    ("call", "reason"),
    [
        ("quote(text)", "in urllib.parse.quote_from_bytes: tla-py can't translate isinstance against bytearray"),
    ],
)
def test_explain_names_where_library_code_stops(tmp_path: Path, call: str, reason: str):
    path = _model(
        tmp_path,
        f"""
        from posixpath import normpath
        from typing import Literal
        from urllib.parse import quote

        out = ""


        def act(text: Literal["a b", "c"]) -> None:
            global out
            out = {call}
        """,
    )
    assert reason in (explain(load_model(path))["act"] or "")


def test_a_str_holding_control_characters_round_trips_through_tlc(tmp_path: Path):
    """TLC prints \\x00 and \\x1c raw in a trace: the trace must still read back as the state Python reached."""
    path = _model(
        tmp_path,
        """
        from typing import Literal

        CONTROLS = "\\x00\\x1c\\x7f"
        shown = ""


        def add(index: Literal[0, 1, 2]) -> None:
            global shown
            shown += CONTROLS[index]


        def short() -> bool:
            return len(shown) < 2 or shown.isspace()
        """,
    )
    _agrees(path, tmp_path / "tlc")

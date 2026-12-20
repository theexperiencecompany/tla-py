"""Check PyLib's operators against CPython, expression by expression, in one TLC run.

Each case is a Python expression over literals. It is translated as the body of a function, TLC
evaluates it in an ASSUME, and the result must equal what CPython gives for the same expression:
the same value, or an exception of the same class with the same message. A Gap (a construct tla-py
refuses at run time) counts only where the case expects one.

Usage: python -m tests.conformance CASES_MODULE OUTPUT_DIR, or through tests/test_conformance.py.
"""

import datetime
import importlib
import json
import math
import re
import subprocess
import sys
import warnings
from dataclasses import dataclass
from pathlib import Path

from tla_py.model import load_model
from tla_py.objects import HEAP_FIELD
from tla_py.tla_values import format_value
from tla_py.tlc_run import find_java, tlc_command
from tla_py.translate import TranslationError, _Translator, runtime_modules, to_tla

# A probe's state when the translation has a heap: an empty one, the probes holding no state of their own.
EMPTY_HEAP = f"([{HEAP_FIELD} |-> <<>>])"

CHUNK = 400
# The modules a case may use, imported by the probe module and given to eval alike.
PROBE_IMPORTS = (
    "import datetime\nimport json\nimport math\nimport re\nfrom datetime import UTC, timedelta, timezone\n\n\n"
)
NAMESPACE = {"datetime": datetime, "json": json, "math": math, "re": re, "UTC": datetime.UTC}
NAMESPACE |= {"timedelta": datetime.timedelta, "timezone": datetime.timezone}
RESULT = re.compile(r'^"(\d+)\|(\w+)\|(.*)"$')


@dataclass(frozen=True)
class Outcome:
    """What one case did under TLC: agree, mismatch (with the TLC side), gap, or refused (translation)."""

    case: str
    verdict: str
    detail: str = ""


def expected(expression: str) -> tuple[str, str]:
    """CPython's result: ("value", TLA+ literal), ("raise", "Class|message"), or ("gap", why) for a value
    tla-py can't hold, such as a non-ASCII str."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        try:
            value = eval(expression, dict(NAMESPACE))  # noqa: S307 - this repo's own literals
        except Exception as error:  # noqa: BLE001 - every exception is a result to compare
            return "raise", f"{type(error).__name__}|{error}"
    try:
        return "value", to_tla(value)
    except TranslationError as error:
        return "gap", str(error)


def run(cases: list[str], workdir: Path) -> list[Outcome]:
    """Translate and evaluate every case; return one Outcome per case, in order."""
    outcomes = []
    for start in range(0, len(cases), CHUNK):
        outcomes += _run_chunk(cases[start : start + CHUNK], workdir / f"chunk{start // CHUNK}")
    return outcomes


def _run_chunk(cases: list[str], workdir: Path) -> list[Outcome]:
    """One TLC run over a few hundred cases; a module over thousands of them outgrows TLC's heap."""
    workdir.mkdir(parents=True, exist_ok=True)
    source = workdir / "probes.py"
    source.write_text(
        PROBE_IMPORTS + "".join(f"def p{index}():\n    return {case}\n\n\n" for index, case in enumerate(cases))
    )
    model = load_model(source)
    translator = _Translator(model)
    outcomes: dict[int, Outcome] = {}
    checks: dict[int, str] = {}
    for index, case in enumerate(cases):
        recursive, definitions = len(translator.recursive), len(translator.definitions)
        try:
            translator._compile_functions([f"p{index}"])
        except TranslationError as error:
            # Drop what the refused probe left half-built, so the module stays well-formed.
            del translator.recursive[recursive:], translator.definitions[definitions:]
            translator.functions.pop(f"p{index}", None)
            outcomes[index] = Outcome(case, "refused", str(error))
            continue
        kind, want = expected(case)
        # With lists, dicts and sets in the heap, what a probe returns is read out of its heap.
        returned = f"Load(r.{HEAP_FIELD}, r.ret)" if translator.holds_containers else "r.ret"
        call = f"F_p{index}(Env_p{index}{EMPTY_HEAP if translator.has_heap else ''})"
        if kind == "gap":
            check = (
                f'LET r == {call} IN IF r.ctl = "raise" /\\ r.exc.cls = "TlaPyGap" THEN Out({index}, "gap", r.exc.msg) '
                f'ELSE Out({index}, "got", IF r.ctl = "raise" THEN r.exc.cls ELSE Repr({returned}))'
            )
        elif kind == "value":
            check = (
                f'LET r == {call} IN IF r.ctl = "raise" /\\ r.exc.cls = "TlaPyGap" THEN Out({index}, "gap", r.exc.msg) '
                f'ELSE IF r.ctl = "raise" THEN Out({index}, "got", r.exc.cls \\o "|" \\o r.exc.msg) '
                f'ELSE IF {returned} = {want} THEN Out({index}, "agree", "") ELSE Out({index}, "got", Repr({returned}))'
            )
        else:
            cls, message = want.split("|", 1)
            check = (
                f'LET r == {call} IN IF r.ctl # "raise" THEN Out({index}, "got", Repr({returned})) '
                f'ELSE IF r.exc.cls = "TlaPyGap" THEN Out({index}, "gap", r.exc.msg) '
                f"ELSE IF r.exc.cls = {json.dumps(cls)} /\\ r.exc.msg = {format_value(message)} "
                f'THEN Out({index}, "agree", "") '
                f'ELSE Out({index}, "got", r.exc.cls \\o "|" \\o r.exc.msg)'
            )
        checks[index] = f"ASSUME PrintT({check})"
    functions = translator.functions.values()
    header = [
        "---- MODULE Probes ----",
        "EXTENDS PyLib",
        'Out(i, verdict, detail) == ToString(i) \\o "|" \\o verdict \\o "|" \\o detail',
        "ToFrozenSet(s) == LET r == ToSet(s) IN IF IsExc(r) THEN r ELSE PyFrozenSet(r.v)",
        *(translator.classes.definitions() if translator.has_heap else []),
        *([f"RECURSIVE {', '.join(translator.recursive)}"] if translator.recursive else []),
        *(translator._env_operator(function) for function in functions),
        *translator.definitions,
        *(code for function in functions for code in function.code if code.startswith("F_")),
    ]
    for name, text in runtime_modules(translator.alphabet).items():
        (workdir / f"{name}.tla").write_text(text, encoding="utf-8")
    (workdir / "Probes.cfg").write_text("\n")
    while checks:
        output = _tlc(workdir, "\n".join([*header, *checks.values(), "===="]) + "\n")
        for line in output.split("\n"):
            match = RESULT.match(line.strip())
            if match:
                index = int(match.group(1))
                verdict, detail = match.group(2), match.group(3) or ""
                if verdict == "got":
                    verdict, detail = "mismatch", f"python {expected(cases[index])[1]} / tla {detail}"
                outcomes[index] = Outcome(cases[index], verdict, detail)
                checks.pop(index, None)
        if "Parsing or semantic analysis failed" in output:
            raise RuntimeError("the probe module doesn't parse:\n" + "\n".join(output.splitlines()[-20:]))
        if checks:
            # TLC stops at the first case whose evaluation fails: record it and run the rest again.
            failed = next(iter(checks))
            error = " ".join(line for line in output.splitlines() if not line.startswith(("Parsing", "Semantic")))
            outcomes[failed] = Outcome(cases[failed], "tlc-error", error[-400:])
            checks.pop(failed)
    return [outcomes[index] for index in range(len(cases))]


def _tlc(workdir: Path, module: str) -> str:
    (workdir / "Probes.tla").write_text(module, encoding="utf-8")
    return subprocess.run(  # noqa: S603 - a fixed command line
        tlc_command(find_java(), "-nowarning", "Probes.tla"),
        cwd=workdir,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    ).stdout


def main() -> None:
    cases = importlib.import_module(sys.argv[1]).CASES
    outcomes = run(cases, Path(sys.argv[2]))
    bad = [outcome for outcome in outcomes if outcome.verdict not in ("agree", "gap", "refused")]
    for outcome in outcomes:
        if outcome.verdict != "agree":
            print(f"{outcome.verdict}\t{outcome.case}\t{outcome.detail}")
    print(f"{len(outcomes) - len(bad)} of {len(outcomes)} agree or are gaps")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()

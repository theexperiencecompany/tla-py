"""Check random models with TLC and with Python; every disagreement is a tla-py bug.

Usage: python -m tests.fuzz.run START COUNT OUTPUT_DIR [async|objects]
With async, the models' actions are async functions and up to two tasks are in flight.
With objects, the models hold class instances, dataclasses and Enums, and use keywords and decorators.
Writes one line per seed to OUTPUT_DIR/results.tsv and keeps the source of every
seed that disagrees, fails to translate, or crashes, so it can be replayed.
"""

import sys
import time
import traceback
from pathlib import Path

from tests.fuzz.generate import generate, generate_async, generate_objects
from tla_py.checker import check
from tla_py.crosscheck import find_differences
from tla_py.model import Model, load_model
from tla_py.tasks import SharedStateError, UnschedulableAwaitError
from tla_py.tlc import run_tlc
from tla_py.translate import TranslationError, translate

SETTINGS = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 20_000, "max_tasks": 2}


def main() -> None:
    start, count, output = int(sys.argv[1]), int(sys.argv[2]), Path(sys.argv[3])
    make = {"async": generate_async, "objects": generate_objects}.get(sys.argv[4] if sys.argv[4:] else "", generate)
    output.mkdir(parents=True, exist_ok=True)
    with (output / "results.tsv").open("a") as results:
        for seed in range(start, start + count):
            source = output / "models" / f"seed_{seed}.py"
            source.parent.mkdir(exist_ok=True)
            source.write_text(make(seed))
            started = time.monotonic()
            try:
                verdict, detail = _compare(load_model(source), output / "work" / str(seed))
            except Exception as error:
                verdict = "CRASH"
                detail = f"{type(error).__name__}: {str(error).splitlines()[0][:200]}"
                (output / f"crash_{seed}.txt").write_text(traceback.format_exc())
            if verdict in ("agree", "refused"):
                source.unlink()
            results.write(f"{seed}\t{verdict}\t{time.monotonic() - started:.2f}\t{detail}\n")
            results.flush()
    (output / "DONE").touch()


def _compare(model: Model, work: Path) -> tuple[str, str]:
    """Run both engines; code both refuse is "refused", code only one refuses is a finding."""
    try:
        direct = check(model, **SETTINGS)
    except (SharedStateError, UnschedulableAwaitError) as error:
        direct = error
    try:
        spec = translate(model, **SETTINGS)
    except TranslationError as error:
        spec = error
    if isinstance(direct, Exception) or isinstance(spec, Exception):
        if isinstance(direct, Exception) and isinstance(spec, Exception):
            return "refused", f"{type(direct).__name__} / {spec}"[:200]
        refused = direct if isinstance(direct, Exception) else spec
        side = "python" if isinstance(direct, Exception) else "tla"
        return f"REFUSED-{side.upper()}-ONLY", f"{type(refused).__name__}: {refused}"[:200]
    tlc = run_tlc(model, spec, is_strict_throws=False, workdir=work, max_tasks=2).result
    differences = find_differences(direct, tlc)
    return ("DISAGREE" if differences else "agree"), "; ".join(differences) or f"{direct.outcome} {direct.distinct}"


if __name__ == "__main__":
    main()

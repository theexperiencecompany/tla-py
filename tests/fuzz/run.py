"""Check random models with TLC and with Python; every disagreement is a tla-py bug.

Usage: python -m tests.fuzz.run START COUNT OUTPUT_DIR
Writes one line per seed to OUTPUT_DIR/results.tsv and keeps the source of every
seed that disagrees, fails to translate, or crashes, so it can be replayed.
"""

import sys
import time
import traceback
from pathlib import Path

from tests.fuzz.generate import generate
from tla_py.checker import check
from tla_py.crosscheck import find_differences
from tla_py.model import load_model
from tla_py.tlc import run_tlc
from tla_py.translate import translate

SETTINGS = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 20_000}


def main() -> None:
    start, count, output = int(sys.argv[1]), int(sys.argv[2]), Path(sys.argv[3])
    output.mkdir(parents=True, exist_ok=True)
    with (output / "results.tsv").open("a") as results:
        for seed in range(start, start + count):
            source = output / "models" / f"seed_{seed}.py"
            source.parent.mkdir(exist_ok=True)
            source.write_text(generate(seed))
            started = time.monotonic()
            try:
                model = load_model(source)
                direct = check(model, **SETTINGS)
                spec = translate(model, **SETTINGS)
                tlc = run_tlc(model, spec, is_strict_throws=False, workdir=output / "work" / str(seed)).result
                differences = find_differences(direct, tlc)
                verdict = "DISAGREE" if differences else "agree"
                detail = "; ".join(differences) or f"{direct.outcome} {direct.distinct}"
            except Exception as error:
                verdict = "CRASH"
                detail = f"{type(error).__name__}: {str(error).splitlines()[0][:200]}"
                (output / f"crash_{seed}.txt").write_text(traceback.format_exc())
            if verdict == "agree":
                source.unlink()
            results.write(f"{seed}\t{verdict}\t{time.monotonic() - started:.2f}\t{detail}\n")
            results.flush()
    (output / "DONE").touch()


if __name__ == "__main__":
    main()

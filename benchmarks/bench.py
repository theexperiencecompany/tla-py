"""Time TLC on tla-py's translation of each model, and check every verdict against the Python engine.

Usage:
  python -m benchmarks.bench OUT.json [MODEL_OR_DIR ...] [--repeat 3] [--fuzz sync:0-20] [--fuzz async:0-20]
  python -m benchmarks.bench --compare BEFORE.json AFTER.json

Each model runs --repeat times; the table shows medians. The wall time splits into TLC's phases
(startup: JVM start, parse: SANY, init: initial states, search: the state graph and shutdown).
A model whose TLC verdict, distinct-state count or trace length differs from the Python engine's
is marked DISAGREE: a speedup that changes a verdict is a bug, not a speedup.
"""

import argparse
import json
import os
import statistics
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from tests.fuzz.generate import generate, generate_async
from tla_py.checker import check
from tla_py.crosscheck import find_differences
from tla_py.model import load_model
from tla_py.tlc import TranslationGapError, run_tlc
from tla_py.translate import translate

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MODELS = [ROOT / "examples", ROOT / "tests" / "models"]
SETTINGS = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 1_000_000, "max_tasks": 2}
PHASES = ("startup", "parse", "init", "search")


@dataclass
class Measurement:
    model: str
    outcome: str
    distinct: int
    generated: int
    trace: int
    agrees: bool
    wall: float
    phases: dict[str, float]

    @property
    def states_per_second(self) -> float:
        search = self.phases.get("search", 0.0) + self.phases.get("init", 0.0)
        return self.distinct / search if search else 0.0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("output", type=Path)
    parser.add_argument("models", type=Path, nargs="*")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--fuzz", action="append", default=[], help="sync:START-END or async:START-END")
    parser.add_argument("--compare", type=Path, help="print BEFORE (this) against OUTPUT, run nothing")
    options = parser.parse_args()
    if options.compare:
        _print_comparison(_load(options.compare), _load(options.output))
        return
    models = _model_files(options.models or DEFAULT_MODELS)
    models += _fuzz_corpus(options.fuzz, Path(tempfile.mkdtemp(prefix="tla-py-bench-")) / "fuzz")
    print(f"load: {os.getloadavg()[0]:.2f}  models: {len(models)}  repeat: {options.repeat}", flush=True)
    results: list[Measurement] = []
    for path in models:
        measurement = _measure(path, options.repeat)
        if measurement is None:
            continue
        results.append(measurement)
        print(_row(measurement), flush=True)
    options.output.write_text(json.dumps([asdict(result) for result in results], indent=1))
    disagreements = [result.model for result in results if not result.agrees]
    if disagreements:
        print(f"DISAGREE: {', '.join(disagreements)}")
        sys.exit(1)


def _model_files(paths: list[Path]) -> list[Path]:
    files: list[Path] = []
    for path in paths:
        if path.is_dir():
            files += sorted(file for file in path.rglob("*.py") if file.name != "__init__.py")
        else:
            files.append(path)
    return files


def _fuzz_corpus(specs: list[str], directory: Path) -> list[Path]:
    directory.mkdir()
    files = []
    for spec in specs:
        kind, _colon, seeds = spec.partition(":")
        start, _dash, end = seeds.partition("-")
        make = generate_async if kind == "async" else generate
        for seed in range(int(start), int(end)):
            file = directory / f"fuzz_{kind}_{seed}.py"
            file.write_text(make(seed))
            files.append(file)
    return files


def _measure(path: Path, repeat: int) -> Measurement | None:
    """Run TLC repeat times and Python once; None when either engine refuses the model."""
    try:
        model = load_model(path)
        direct = check(model, **SETTINGS)
        spec = translate(model, **SETTINGS)
    except Exception as error:
        # The test models include ones built to be refused; the corpus measures what both engines check.
        print(f"skip {path.name}: {type(error).__name__}", flush=True)
        return None
    runs = []
    for _ in range(repeat):
        started = time.monotonic()
        try:
            run = run_tlc(model, spec, is_strict_throws=False, workdir=Path(tempfile.mkdtemp(prefix="tla-py-bench-")))
        except TranslationGapError:
            print(f"skip {path.name}: TranslationGapError", flush=True)
            return None
        runs.append((time.monotonic() - started, run))
    walls = [wall for wall, _run in runs]
    result = runs[0][1].result
    return Measurement(
        model=_name(path),
        outcome=str(result.outcome),
        distinct=result.distinct,
        generated=result.generated,
        trace=len(result.trace),
        agrees=not find_differences(direct, result),
        wall=statistics.median(walls),
        phases={phase: statistics.median(run.phases.get(phase, 0.0) for _wall, run in runs) for phase in PHASES},
    )


def _name(path: Path) -> str:
    return f"{path.parent.name}/{path.stem}"


def _row(result: Measurement) -> str:
    phases = " ".join(f"{result.phases.get(phase, 0.0):6.2f}" for phase in PHASES)
    verdict = "" if result.agrees else "  DISAGREE"
    return (
        f"{result.model:42} {result.outcome:9} {result.distinct:>8} trace {result.trace:>3}  "
        f"wall {result.wall:6.2f}  [{phases}]  {result.states_per_second:9.0f} st/s{verdict}"
    )


def _load(path: Path) -> dict[str, Measurement]:
    return {item["model"]: Measurement(**item) for item in json.loads(path.read_text())}


def _print_comparison(before: dict[str, Measurement], after: dict[str, Measurement]) -> None:
    print(f"{'model':42} {'states':>8} {'before s':>9} {'after s':>8} {'speedup':>8} {'st/s before':>12} {'after':>10}")
    total_before = total_after = 0.0
    for name, old in before.items():
        new = after.get(name)
        if new is None:
            print(f"{name:42} missing after")
            continue
        same = (old.outcome, old.distinct, old.trace) == (new.outcome, new.distinct, new.trace) and new.agrees
        total_before += old.wall
        total_after += new.wall
        print(
            f"{name:42} {new.distinct:>8} {old.wall:9.2f} {new.wall:8.2f} {old.wall / new.wall:7.1f}x "
            f"{old.states_per_second:12.0f} {new.states_per_second:10.0f}{'' if same else '  CHANGED'}"
        )
    print(f"{'total':42} {'':>8} {total_before:9.2f} {total_after:8.2f} {total_before / total_after:7.1f}x")


if __name__ == "__main__":
    main()

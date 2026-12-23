"""Time TLC (or Manyan) on tla-py's translation of each model, and check every verdict against the Python engine.

Usage:
  python -m benchmarks.bench OUT.json [MODEL_OR_DIR ...] [--checker tlc|manyan] [--repeat 3]
      [--fuzz sync:0-20] [--fuzz async:0-20]
  python -m benchmarks.bench --compare BEFORE.json AFTER.json

Each model runs --repeat times; the table shows medians. The wall time splits into TLC's phases
(startup: JVM start, parse: SANY, init: initial states, search: the state graph and shutdown).
A model whose TLC verdict, distinct-state count or trace length differs from the Python engine's
is marked DISAGREE: a speedup that changes a verdict is a bug, not a speedup.
"""

import argparse
import json
import os
import resource
import statistics
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from tests.fuzz.generate import generate, generate_async
from tla_py.checker import check
from tla_py.cli_model import UNCHECKABLE
from tla_py.crosscheck import find_differences
from tla_py.model import load_model
from tla_py.tla_values import TlaValueError
from tla_py.tlc import TlcError, TranslationGapError, run_tlc
from tla_py.tlc_cache import CACHE_ENVIRONMENT_VARIABLE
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
    # User plus system seconds of every TLC process the run started; load moves it far less than wall.
    cpu: float
    phases: dict[str, float]

    @property
    def states_per_second(self) -> float:
        search = self.phases.get("search", 0.0) + self.phases.get("init", 0.0)
        return self.distinct / search if search else 0.0

    @property
    def states_per_cpu_second(self) -> float:
        return self.distinct / self.cpu if self.cpu else 0.0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("output", type=Path)
    parser.add_argument("models", type=Path, nargs="*")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--checker", choices=("tlc", "manyan"), default="tlc", help="the model checker to time")
    parser.add_argument("--pause", type=float, default=0.0, help="idle seconds before each TLC run, for a cool CPU")
    parser.add_argument("--fuzz", action="append", default=[], help="sync:START-END or async:START-END")
    parser.add_argument("--compare", type=Path, help="print BEFORE (this) against OUTPUT, run nothing")
    options = parser.parse_args()
    if options.compare:
        _print_comparison(_load(options.compare), _load(options.output))
        return
    # Every repeat times a real TLC run; a cached output would time nothing.
    os.environ[CACHE_ENVIRONMENT_VARIABLE] = "0"
    models = _model_files(options.models or DEFAULT_MODELS)
    models += _fuzz_corpus(options.fuzz, Path(tempfile.mkdtemp(prefix="tla-py-bench-")) / "fuzz")
    print(f"load: {os.getloadavg()[0]:.2f}  models: {len(models)}  repeat: {options.repeat}", flush=True)
    results: list[Measurement] = []
    for path in models:
        measurement = _measure(path, options.repeat, options.pause, options.checker)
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


def _measure(path: Path, repeat: int, pause: float, checker: str) -> Measurement | None:
    """Run the checker repeat times and Python once; None when either engine refuses the model."""
    try:
        model = load_model(path)
        direct = check(model, **SETTINGS)
        spec = translate(model, **SETTINGS)
    except (Exception, *UNCHECKABLE) as error:
        # The test models include ones built to be refused; the corpus measures what both engines check.
        print(f"skip {path.name}: {type(error).__name__}", flush=True)
        return None
    runs = []
    for _ in range(repeat):
        time.sleep(pause)
        started = time.monotonic()
        cpu_before = _children_cpu()
        try:
            run = run_tlc(
                model,
                spec,
                is_strict_throws=False,
                workdir=Path(tempfile.mkdtemp(prefix="tla-py-bench-")),
                checker=checker,
            )
        except (TranslationGapError, TlcError, TlaValueError) as error:
            print(f"skip {path.name}: {type(error).__name__}", flush=True)
            return None
        runs.append((time.monotonic() - started, _children_cpu() - cpu_before, run))
    walls = [wall for wall, _cpu, _run in runs]
    result = runs[0][2].result
    return Measurement(
        model=_name(path),
        outcome=str(result.outcome),
        distinct=result.distinct,
        generated=result.generated,
        trace=len(result.trace),
        agrees=not find_differences(model, direct, result),
        wall=statistics.median(walls),
        cpu=statistics.median(cpu for _wall, cpu, _run in runs),
        phases={phase: statistics.median(run.phases.get(phase, 0.0) for _wall, _cpu, run in runs) for phase in PHASES},
    )


def _children_cpu() -> float:
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


def _name(path: Path) -> str:
    return f"{path.parent.name}/{path.stem}"


def _row(result: Measurement) -> str:
    phases = " ".join(f"{result.phases.get(phase, 0.0):6.2f}" for phase in PHASES)
    verdict = "" if result.agrees else "  DISAGREE"
    return (
        f"{result.model:42} {result.outcome:9} {result.distinct:>8} trace {result.trace:>3}  "
        f"wall {result.wall:6.2f} cpu {result.cpu:6.2f}  [{phases}]  {result.states_per_second:7.0f} st/s "
        f"{result.states_per_cpu_second:7.0f} st/cpu-s{verdict}"
    )


def _load(path: Path) -> dict[str, Measurement]:
    return {item["model"]: Measurement(**item) for item in json.loads(path.read_text())}


def _print_comparison(before: dict[str, Measurement], after: dict[str, Measurement]) -> None:
    print(
        f"{'model':40} {'states':>7} {'wall before':>11} {'after':>6} {'speedup':>7} "
        f"{'cpu before':>10} {'after':>6} {'speedup':>7} {'st/cpu-s before':>15} {'after':>7}"
    )
    totals = {"wall before": 0.0, "wall after": 0.0, "cpu before": 0.0, "cpu after": 0.0}
    for name, old in before.items():
        new = after.get(name)
        if new is None:
            print(f"{name:40} missing after")
            continue
        same = (old.outcome, old.distinct, old.trace) == (new.outcome, new.distinct, new.trace) and new.agrees
        totals["wall before"] += old.wall
        totals["wall after"] += new.wall
        totals["cpu before"] += old.cpu
        totals["cpu after"] += new.cpu
        print(
            f"{name:40} {new.distinct:>7} {old.wall:11.2f} {new.wall:6.2f} {old.wall / new.wall:6.1f}x "
            f"{old.cpu:10.2f} {new.cpu:6.2f} {old.cpu / new.cpu:6.1f}x "
            f"{old.states_per_cpu_second:15.0f} {new.states_per_cpu_second:7.0f}{'' if same else '  CHANGED'}"
        )
    print(
        f"{'total':40} {'':>7} {totals['wall before']:11.2f} {totals['wall after']:6.2f} "
        f"{totals['wall before'] / totals['wall after']:6.1f}x {totals['cpu before']:10.2f} {totals['cpu after']:6.2f} "
        f"{totals['cpu before'] / totals['cpu after']:6.1f}x"
    )


if __name__ == "__main__":
    main()

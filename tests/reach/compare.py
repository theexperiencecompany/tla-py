"""Compare the three scores tests/reach/compare.sh made: main, this checkout, and this checkout with tests.

Usage: python -m tests.reach.compare OUTPUT_DIR TESTS_DIR [--names] PACKAGE...
A package whose tests gave no score takes the one without tests, so no package leaves the average. --names prints
which packages went down and why tests went unused; leave it out for a set nobody may look into.
"""

import collections
import json
import re
import statistics
import sys
from pathlib import Path

RUNS = ("main", "branch", "tests")
# A change in one package's share smaller than this is a difference between two runs of the same code.
SAME = 0.002
SHOWN = 10


def _lines(file: Path) -> list[str]:
    return file.read_text().split() if file.is_file() else []


def last_score(file: Path) -> dict[str, object] | None:
    for line in reversed(file.read_text().splitlines() if file.is_file() else []):
        try:
            return json.loads(line)
        except ValueError:
            continue
    return None


def why_unused(package: str, out: Path, tests: Path, score: dict[str, object] | None) -> str | None:
    """Why the with-tests score of a package owes nothing to its tests; None when it does."""
    source = json.loads((tests / package / "source.json").read_text())
    if not source["paths"]:
        return "no tests found"
    if score is not None:
        is_used = score["tests"].get("calls")  # type: ignore[attr-defined]
        return None if is_used else "tests ran but no call of the package's returned"
    said = out / "tests" / f"{package}.err"
    err = said.read_text(errors="replace") if said.is_file() else ""
    for pattern, reason in (
        (r"dependencies are too large", "its test dependencies are over the size limit"),
        (r"No module named", "no test ran: a module is missing"),
        (r"pytest itself failed", "no test ran: pytest can't start"),
        (r"unrecognized arguments|unknown config|INTERNALERROR|UsageError|ERROR: ", "no test ran: pytest can't start"),
        (r"ImportError|cannot import name", "no test ran: an import fails"),
        (r"no test ran", "no test ran: other"),
        (r"can't be put back", "what the tests changed can't be put back"),
        (r"MemoryError", "out of memory"),
        (r"Traceback", "the recorder crashed"),
    ):
        if re.search(pattern, err):
            return reason
    return "killed while the tests ran: time, memory or the process exiting"


def main() -> None:
    out, tests = Path(sys.argv[1]), Path(sys.argv[2])
    named = sys.argv[3] == "--names"
    packages = sys.argv[3 + named :]
    scores = {run: {name: last_score(out / run / f"{name}.json") for name in packages} for run in RUNS}
    unused = {
        name: why
        for name in packages
        if scores["branch"][name] and (why := why_unused(name, out, tests, scores["tests"][name]))
    }
    for name in packages:
        if not scores["tests"][name]:
            scores["tests"][name] = scores["branch"][name]
    scored = [name for name in packages if all(scores[run][name] for run in RUNS)]
    some = [name for name in packages if any(scores[run][name] for run in RUNS)]
    only = len(some) - len(scored)
    print(f"{len(packages)} packages, {len(scored)} scored in all three; scored in only some: {only}")

    shares = {}
    for run in RUNS:
        counts: collections.Counter[str] = collections.Counter()
        shares[run] = {}
        for name in scored:
            found = scores[run][name]["counts"]  # type: ignore[index]
            counts.update(found)
            shares[run][name] = found.get("lines run", 0) / found["lines"]
        calls = sum(count for what, count in counts.items() if what.startswith("calls "))
        loads = [float(line) for name in scored for line in _lines(out / run / f"{name}.load")]
        print(
            f"{run:>6}: load {statistics.median(loads or [0]):.0f} typical, {max(loads, default=0):.0f} at most, "
            f"as containers started and ended"
        )
        print(
            f"{run:>6}: {statistics.mean(shares[run].values()):.1%} of an average package's lines run; "
            f"noise {counts['calls crashed'] / max(calls, 1):.1%} of {calls:,} calls; {counts['lines']:,} lines seen"
        )
    differing = sum(
        len({scores[run][name]["counts"]["lines"] for run in RUNS}) > 1  # type: ignore[index]
        for name in scored
    )
    print(f"packages whose line count differs between runs (cut off by time): {differing}")

    reasons = collections.Counter(why for name, why in unused.items() if name in scored)
    print(f"tests used for {len(scored) - sum(reasons.values())} of {len(scored)} packages; not used:")
    for why, count in reasons.most_common():
        print(f"  {count:4}  {why}")
    for after, before in (("branch", "main"), ("tests", "branch"), ("tests", "main")):
        change = {name: shares[after][name] - shares[before][name] for name in scored}
        down = sorted((value, name) for name, value in change.items() if value < -SAME)
        shown = [f"{name} {value * 100:.1f}" if named else f"{value * 100:.1f}" for value, name in down]
        print(
            f"{before} -> {after}: {sum(value > SAME for value in change.values())} up, {len(down)} down: "
            f"{', '.join(shown) or 'none'}"
        )
    if not named:
        return
    for name, why in sorted(unused.items(), key=lambda item: item[1]):
        print(f"  unused {name}: {why}")
    lost: collections.Counter[str] = collections.Counter()
    for name in scored:
        score = scores["tests"][name]
        lost.update({why: missed / score["counts"]["lines"] for why, missed in score["lost"].items()})  # type: ignore[index]
    print("lines not reached with tests, as a share of an average package:")
    for why, count in lost.most_common(SHOWN):
        print(f"  {count / len(scored):6.1%}  {why}")


if __name__ == "__main__":
    main()

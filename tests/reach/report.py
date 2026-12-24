"""Add up the scores in some folders, a line each, then what lost the most: python -m tests.reach.report FOLDER..."""

import collections
import json
import statistics
import sys
from pathlib import Path

SHOWN = 25


def total(folder: Path) -> tuple[collections.Counter[str], collections.Counter[str], list[float]]:
    """Counts and losses added up, and each package's own share of lines run: no big package drowns the rest."""
    counts: collections.Counter[str] = collections.Counter()
    lost: collections.Counter[str] = collections.Counter()
    shares: list[float] = []
    for file in sorted(folder.glob("*.json")):
        # A package killed while it wrote leaves half a line; the one before it holds.
        for line in reversed(file.read_text().splitlines()):
            try:
                score = json.loads(line)
            except ValueError:
                continue
            found = score["counts"]
            counts.update(found)
            shares.append(found.get("lines run", 0) / found["lines"])
            # Each package's losses as shares of its own code, for the same reason.
            lost.update({why: missed / found["lines"] for why, missed in score["lost"].items()})
            break
    return counts, lost, shares


def main() -> None:
    for folder in map(Path, sys.argv[1:]):
        counts, lost, shares = total(folder)
        if not shares:
            print(f"{folder.name}: no scores")
            continue
        calls = sum(count for name, count in counts.items() if name.startswith("calls "))
        print(
            f"{folder.name}: {statistics.mean(shares):.1%} of an average package's lines run ({len(shares)} packages); "
            f"{counts['lines run'] / counts['lines']:.1%} of all {counts['lines']:,}, "
            f"{counts['functions run'] / counts['functions']:.1%} of {counts['functions']:,} functions, "
            f"noise {counts['calls crashed'] / max(calls, 1):.1%} of {calls:,} calls"
        )
        for source in sorted({name.split(", ", 1)[1] for name in counts if name.startswith("  ")}):
            made = sum(count for name, count in counts.items() if name.endswith(source))
            print(f"    {counts[f'  crashed, {source}'] / made:6.1%} noise in {made:,} calls {source}")
        if folder == Path(sys.argv[-1]):
            for why, count in lost.most_common(SHOWN):
                print(f"  {count / len(shares):6.1%}  {why}")


if __name__ == "__main__":
    main()

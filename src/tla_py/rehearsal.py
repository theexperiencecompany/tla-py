"""See what a project's async calls do in situations its tests don't make, by running those tests again.

Each rule (overlap.py) says what to do instead of one call a test makes, and what must hold then, so no one writes a
rule for the project. What they find rests on no promise of the project's: it is worth a look and never a verdict.

The tests run in a process of their own (rerun.py), as they are cut short, cancelled and made to fail there, which
must not reach the check itself.
"""

import json
import os
import shlex
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from tla_py import overlap, stopped
from tla_py.recorded import TestsError

RULES = (overlap, stopped)
# The first word of a schedule, and the rule that reads the rest.
VERBS = {verb: rule for rule in RULES for verb in rule.VERBS}
SHOWN_LINES = 3
# One mistake shows in every call that makes it.
MAX_SHOWN = 5


@dataclass(frozen=True)
class Finding:
    """What a rule found: one sentence that says what is wrong, the lines that show it, and how to see it again."""

    file: str
    title: str
    lines: tuple[str, ...]
    test: str
    schedule: str


@dataclass(frozen=True)
class Rehearsed:
    """What the rules found, and how much they tried."""

    findings: tuple[Finding, ...]
    pairs: int
    pairs_tried: int
    runs: int
    # The tests there was no time to look for calls in.
    tests_left: int
    # Those whose copy of the process came to an end before they did.
    tests_broken: int


def has_async_code(files: Sequence[Path]) -> bool:
    return any("async" in file.read_text(encoding="utf-8", errors="replace") for file in files if file.is_file())


def is_scene(schedule: str | None) -> bool:
    """Whether a schedule to replay is one a finding of these rules named."""
    return schedule is not None and schedule.partition(" ")[0] in VERBS


def rehearse(files: Sequence[Path], tests: Sequence[str], only_class: str, schedule: str) -> Rehearsed:
    """Run the tests again with every rule, or with the one schedule a finding named, and return what was found."""
    with tempfile.TemporaryDirectory() as folder:
        told = Path(folder, "found.json")
        task = {
            "files": [str(file.resolve()) for file in files],
            "tests": list(tests),
            "only_class": only_class,
            "schedule": schedule,
        }
        paths = os.pathsep.join(entry or os.getcwd() for entry in sys.path)
        ended = subprocess.run(
            [sys.executable, "-m", "tla_py.rerun", json.dumps(task), str(told)],
            env={**os.environ, "PYTHONPATH": paths},
            capture_output=True,
            text=True,
            check=False,
        )
        if not told.exists():
            last = "\n".join(f"  {line}" for line in ended.stderr.splitlines()[-SHOWN_LINES:])
            raise TestsError(f"running the tests again ended with exit code {ended.returncode}:\n{last}")
        found = json.loads(told.read_text())
    findings = tuple(Finding(**{**item, "lines": tuple(item["lines"])}) for item in found.pop("findings"))
    return Rehearsed(findings, **found)


def tell(rehearsed: Rehearsed, *, is_replay: bool) -> None:
    """Print what the rules found, and how to see each finding again."""
    if is_replay:
        print("Replayed." if rehearsed.findings else "Replayed: that no longer happens.")
    elif rehearsed.pairs or rehearsed.tests_left or rehearsed.tests_broken:
        tried = f"{rehearsed.pairs_tried} of {rehearsed.pairs}" if rehearsed.pairs_tried < rehearsed.pairs else "all"
        missed = f"; no time for {rehearsed.tests_left:,} of the tests" if rehearsed.tests_left else ""
        if rehearsed.tests_broken:
            missed += f"; {rehearsed.tests_broken:,} of the tests broke off when run again"
        what = f"ran the tests again to make their async calls at once ({tried} pairs, {rehearsed.runs:,} runs{missed})"
        if rehearsed.findings:
            print(f"Worth a look: tla-py also {what}. These don't fail the check, as no rule says they may not happen.")
        else:
            print(f"tla-py also {what}: nothing to report.")
    for found in rehearsed.findings[:MAX_SHOWN]:
        print(f"  {found.title}")
        for line in (*found.lines, f"in {found.test}", _replay_command(found)):
            print(f"    {line}")
    if len(rehearsed.findings) > MAX_SHOWN:
        print(f"  and {len(rehearsed.findings) - MAX_SHOWN} more, often for the same reason: fix these first.")


def _replay_command(found: Finding) -> str:
    file, test, schedule = map(shlex.quote, (os.path.relpath(found.file), found.test, found.schedule))
    return f"tla-py {file} --tests {test} --replay {schedule}"

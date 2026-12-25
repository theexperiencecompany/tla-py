"""The process rehearsal.py starts: every test once on the stage, to see which calls it makes, then once per scene.

A test that doesn't pass on tla-py's event loop and clock, or that needs a thread, is left alone.
"""

import contextlib
import dataclasses
import gc
import inspect
import json
import os
import pickle
import select
import signal
import sys
import time
import types
from collections import Counter
from collections.abc import Awaitable, Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import pytest
from _pytest.runner import runtestprotocol

from tla_py import determinism
from tla_py.classes import own_bases
from tla_py.display import show
from tla_py.fingerprint import stored
from tla_py.guard import CALL_ERRORS
from tla_py.model import package_root
from tla_py.recorded import loaded_once, pytest_options
from tla_py.rehearsal import RULES, VERBS, Finding, Rehearsed
from tla_py.scenes import Director, End, is_own_file
from tla_py.stage import Call, Stage, StuckError, on_stage, time_limit, watched
from tla_py.stand_ins import StandInFinder

# Processor time, which a busy machine doesn't stretch: to run every test once, for all the scenes, and for one run.
PART_SECONDS = 60.0
RUN_SECONDS = 5.0
# The same in time that passes: a run that waits for something other than its event loop uses no processor time.
PART_WAIT_SECONDS = 180.0
RUN_WAIT_SECONDS = 10.0
# A copy that hangs where no timer reaches it is killed.
COPY_WAIT_SECONDS = 60.0
# Places tried for one pair of calls, each after other calls than the ones before it.
MAX_PLACES = 30
# How often what a scene shows must come out the same before it is reported.
TIMES_AGAIN = 2
SHOWN_CALL = 80
SHOWN_STEPS = 12
# The methods Python itself calls for a test: calling an object, async with and async for.
EXIT = "__aexit__"
SPECIAL_METHODS = frozenset({"__call__", "__aenter__", EXIT, "__anext__"})


class SceneOfRule(Protocol):
    director: Director | None

    def __call__(self, stage: Stage, call: Call) -> Awaitable[None]: ...

    @property
    def facts(self) -> object:
        """What the rule wants to know of a scene beside how it ended, in plain values."""


@dataclass(frozen=True)
class Place:
    """A call a test makes, and one it made earlier on the same object, or the same call once more."""

    item: pytest.Item
    at: int
    other: int
    # The call and the other one, with their arguments.
    calls: tuple[str, str]
    file: str
    # The test builds the object call by call, so it is one user's.
    is_built: bool

    def shown(self, *, is_other: bool) -> str:
        return self.calls[is_other]

    def name(self, *, is_other: bool) -> str:
        return self.calls[is_other].partition("(")[0]

    def can_repeat(self, *, is_other: bool) -> bool:
        """Whether another user may make the call too: a block that is left once is not left again."""
        return not self.name(is_other=is_other).endswith(EXIT)


@dataclass(frozen=True)
class Played:
    """One scene, played: how it ended, what happened in it, and how many moments each choice had."""

    end: End
    story: tuple[str, ...]
    options: tuple[int, ...]
    stand_ins: tuple[str, ...]
    seconds: float
    facts: object


@dataclass(frozen=True)
class _Made:
    """A call one run of a test made, without the objects of that run."""

    name: str
    shown: str
    receiver: int
    # Of its object's class; empty when that is none of the classes under check.
    file: str
    is_awaited: bool
    is_built: bool


class _Budget:
    """The time for one part of the work, which begins as this is made."""

    def __init__(self) -> None:
        self.ends = _processor_time() + PART_SECONDS
        self.ends_at = time.monotonic() + PART_WAIT_SECONDS

    @property
    def is_spent(self) -> bool:
        return _processor_time() > self.ends or time.monotonic() > self.ends_at


class Rehearsal:
    """The pytest plugin that runs each test again for the rules, and what a rule asks of it."""

    def __init__(self, files: Sequence[Path], tests: Sequence[str], only_class: str, schedule: str) -> None:
        # The files under check as they were imported, once they are.
        self.modules: dict[Path, types.ModuleType] = {}
        self.own_root = str(package_root(files[0]))
        paths = [Path(test.partition("::")[0]) for test in tests]
        self.finder = StandInFinder([path if path.is_dir() else path.parent for path in paths], files)
        self.only_class = only_class
        # The classes under check, and the file of each.
        self.classes: dict[type, str] = {}
        self.schedule = schedule.split()
        self.made: list[tuple[pytest.Item, list[_Made]]] = []
        self.findings: list[Finding] = []
        # What the findings so far are about, where a rule needs only one of each.
        self.known: set[str] = set()
        self.pairs = self.pairs_tried = self.runs = self.tests_left = self.tests_broken = 0
        self.budget = _Budget()

    # ------------------------------------------------------------- the tests

    def pytest_collection_finish(self) -> None:
        """Have the files' classes, and what they inherit from the project, tell the stage of the tests' own calls."""
        seen: set[type] = set()
        for file, module in self.modules.items():
            for cls in {value for value in vars(module).values() if isinstance(value, type)}:
                if cls.__module__ == module.__name__ and self.only_class in ("", cls.__name__):
                    self.classes[cls] = str(file)
                    seen.update(base for base in own_bases(cls) if is_own_file(_file_of(base), self.own_root))
        for cls in seen:
            for name, value in list(vars(cls).items()):
                is_public = not name.startswith("_") or name in SPECIAL_METHODS
                is_generator = inspect.isgeneratorfunction(value) or inspect.isasyncgenfunction(value)
                if isinstance(value, types.FunctionType) and is_public and not is_generator:
                    setattr(cls, name, watched(value))
        self.budget = _Budget()

    @pytest.hookimpl(tryfirst=True)
    def pytest_runtest_protocol(self, item: pytest.Item) -> bool:
        if self.budget.is_spent:
            self.tests_left += 1
            return True

        def run() -> list[_Made]:
            stage = Stage(self.finder.files, self.own_root)
            has_passed = _run(item, stage)
            return [self._made(call, stage) for call in stage.calls] if has_passed and stage.awaited else []

        made = apart(run)
        if made is None:
            self.tests_broken += 1
        elif made:
            self.made.append((item, made))
        return True

    @pytest.hookimpl(wrapper=True)
    def pytest_runtestloop(self) -> Iterator[None]:
        with determinism.applied(has_datetimes=False):
            # Found once here, and not in every copy: each name that holds the clock or a source of randomness.
            gc.freeze()
        result = yield
        if self.schedule:
            self._replay()
        else:
            self._look()
        return result

    def _made(self, call: Call, stage: Stage) -> _Made:
        arguments = [_shown(value) for value in call.arguments]
        arguments += [f"{name}={_shown(value)}" for name, value in call.keywords.items()]
        shown = f"{call.name}({', '.join(arguments)})"
        file = next((self.classes[cls] for cls in type(call.receiver).__mro__ if cls in self.classes), "")
        is_built = any(call.receiver is built for built in stage.built)
        return _Made(call.name, shown[:SHOWN_CALL], id(call.receiver), file, call.index in stage.awaited, is_built)

    # ------------------------------------------------------------- the rules

    def _look(self) -> None:
        """Give every pair of calls one place before any gets a second, until the time is over."""
        pairs = self._places()
        self.pairs = len(pairs)
        self.budget = _Budget()
        found: set[tuple[tuple[str, ...], object]] = set()
        for turn in range(MAX_PLACES):
            for pair, places in pairs.items():
                if self.budget.is_spent:
                    return
                for rule in RULES if turn < len(places) else ():
                    if (pair, rule) not in found and (finding := rule.look(self, places[turn])) is not None:
                        found.add((pair, rule))
                        self.findings.append(finding)
                self.pairs_tried += turn == 0

    def _places(self) -> dict[tuple[str, ...], list[Place]]:
        """The places of each pair of calls, those after other calls and with other arguments than any before first."""
        found: dict[tuple[str, ...], dict[tuple[tuple[str, ...], ...], Place]] = {}
        for item, made in self.made:
            for at, call in enumerate(made):
                if not call.is_awaited or not call.file:
                    continue
                before = [other for other in range(at) if made[other].receiver == call.receiver]
                # The call itself once more, and each other method by its first call.
                others: dict[str, int] = {}
                for other in (at, *before):
                    if not made[other].name.endswith(EXIT):
                        others.setdefault(made[other].name, other)
                earlier = tuple(made[other].name for other in before)
                for name, other in others.items():
                    place = Place(item, at, other, (call.shown, made[other].shown), call.file, call.is_built)
                    same = found.setdefault(tuple(sorted((call.name, name))), {})
                    same.setdefault((earlier, place.calls), place)
        return {pair: _most_different_first(places) for pair, places in found.items()}

    def _replay(self) -> None:
        verb, at, other, *rest = self.schedule
        for item, made in self.made:
            if int(at) < len(made):
                call, before = made[int(at)], made[int(other)]
                place = Place(item, int(at), int(other), (call.shown, before.shown), call.file, call.is_built)
                self.pairs = self.pairs_tried = 1
                finding = VERBS[verb].replay(self, place, [verb, *rest])
                self.findings += [] if finding is None else [finding]

    def play(
        self, place: Place, scene: SceneOfRule, choices: tuple[int, ...] = (), *, delay: float = 0.0
    ) -> Played | None:
        """Run the place's test up to its call and play the scene there; None when that shows nothing."""
        self.runs += 1

        def run() -> Played | None:
            stage = Stage(self.finder.files, self.own_root, scene, place.at, delay, choices)
            started = time.monotonic()
            _run(place.item, stage)
            if stage.is_disturbed or scene.director is None or scene.director.end is None:
                return None
            stand_ins = tuple(dict.fromkeys(stage.stand_ins))
            seconds = time.monotonic() - started
            return Played(scene.director.end, tuple(stage.story), tuple(stage.options), stand_ins, seconds, scene.facts)

        return apart(run)

    def is_certain(self, played: Played, play: Callable[[], Played | None]) -> bool:
        """Whether playing it again ends the same way each time."""
        return all(
            (again := play()) is not None and again.end.together == played.end.together for _ in range(TIMES_AGAIN)
        )

    def finding(self, place: Place, title: str, lines: Sequence[str], schedule: str, about: str = "") -> Finding:
        self.known.add(about)
        return Finding(place.file, title, tuple(lines), place.item.nodeid, schedule)

    def told(self, played: Played, first: str) -> list[str]:
        """What happened in a scene, step by step, and which stand-ins paused for it."""
        steps = [first, *played.story]
        more = [] if len(steps) <= SHOWN_STEPS else [f"{len(steps) - SHOWN_STEPS} more steps"]
        return [f"after {', then '.join([*steps[:SHOWN_STEPS], *more])}", *self.paused(played)]

    def paused(self, played: Played) -> list[str]:
        """Which of the test's stand-ins paused in a scene, as in the test itself they don't."""
        if not played.stand_ins:
            return []
        names = ", ".join(played.stand_ins)
        return [f"where the test's own stand-ins ({names}) were made to pause, as the real calls do"]


def _most_different_first(places: dict[tuple[tuple[str, ...], ...], Place]) -> list[Place]:
    """Places after a run of calls not seen yet come first, short runs before long ones; then other arguments."""
    seen: Counter[tuple[str, ...]] = Counter()
    ranked = []
    for (earlier, *_), place in places.items():
        ranked.append((seen[earlier], len(earlier), place))
        seen[earlier] += 1
    return [place for *_, place in sorted(ranked, key=lambda known: known[:2])]


def _run(item: pytest.Item, stage: Stage) -> bool:
    """Run a test with every fixture set up anew, and say whether it passed."""
    try:
        with on_stage(stage), time_limit(stage, RUN_SECONDS, RUN_WAIT_SECONDS):
            reports = runtestprotocol(item, nextitem=None, log=False)
    except StuckError:
        with contextlib.suppress(Exception):
            item.session._setupstate.teardown_exact(None)
        return False
    return all(report.passed for report in reports)


def apart[Found](run: Callable[[], Found]) -> Found | None:
    """Run it in a copy of this process, so that nothing it changes reaches the next run; None when that breaks.

    Every run then starts from the same state, whatever a test, the code or a scene leaves in a module.
    """
    if not hasattr(os, "fork"):
        return run()
    reading, writing = os.pipe()
    copy = os.fork()
    if copy == 0:
        try:
            with os.fdopen(writing, "wb") as told:
                pickle.dump(run(), told)
        finally:
            # Past everything the parent set up to run at its own end.
            os._exit(0)
    os.close(writing)
    with os.fdopen(reading, "rb") as told:
        if not select.select([told], [], [], COPY_WAIT_SECONDS)[0]:
            os.kill(copy, signal.SIGKILL)
        found = told.read()
    os.waitpid(copy, 0)
    return pickle.loads(found) if found else None  # noqa: S301 - from this program's own copy


def _processor_time() -> float:
    """What this process and the copies it ended have used."""
    return sum(os.times()[:4])


def _file_of(cls: type) -> str:
    file = stored(sys.modules.get(cls.__module__), "__file__")
    return file if isinstance(file, str) else ""


def _shown(value: object) -> str:
    try:
        return show(value)
    except CALL_ERRORS:
        return type(value).__name__


def main(task: str, told: str) -> None:
    asked = json.loads(task)
    files = [Path(file) for file in asked["files"]]
    rehearsal = Rehearsal(files, asked["tests"], asked["only_class"], asked["schedule"])
    sys.meta_path.insert(0, rehearsal.finder)
    # Every scene cuts its test short: nobody reads how that failed, and telling it takes longer than the test.
    options = [*pytest_options(), "--assert=plain", "--tb=no"]
    with loaded_once(files) as modules:
        rehearsal.modules = modules
        pytest.main([*options, *asked["tests"]], plugins=[rehearsal])
    found = Rehearsed(
        tuple(rehearsal.findings),
        rehearsal.pairs,
        rehearsal.pairs_tried,
        rehearsal.runs,
        rehearsal.tests_left,
        rehearsal.tests_broken,
    )
    Path(told).write_text(json.dumps(dataclasses.asdict(found)))


if __name__ == "__main__":
    main(*sys.argv[1:])

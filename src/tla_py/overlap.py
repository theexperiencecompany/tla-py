"""At once is like one after the other: two calls that overlap must end as some order of making them one by one does.

Nothing of the code has to be known for that. Where a test calls an async method, the call is made together with an
earlier one of that object, or with itself, in every order the answers from outside allow. If what the two calls give
fits no order of making them one at a time, they got in each other's way.

An object that is one user's is left out: one with calls that give the object itself, to add the next one to, and one
that says its calls came out of turn, as a protocol does.

Only answers are compared, as what an object holds is full of counters and logs that differ for good reason. An answer
the call never gives on its own, such as "already running", is how code says it is busy, and no finding.
"""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from tla_py.scenes import Director, End, Making
from tla_py.stage import Call, Moment, Stage

if TYPE_CHECKING:
    from tla_py.rehearsal import Finding
    from tla_py.rerun import Place, Played, Rehearsal

TWO, THREE = VERBS = ("at-once", "let-on")
# How many orders of two calls are tried.
MAX_ORDERS = 60
FIRST, SECOND = "the first call", "the second call"
WAITER, OPENER, LATE = "the waiting call", "the call it waits for", "the late call"
# The orders three calls can be made in one by one, by first letters.
IN_TURN = ("wol", "owl", "olw")


@dataclass
class TwoCalls:
    """The test's call and another user's: the second is made once the first is over, or arrives at any moment."""

    other: int
    is_other_first: bool
    is_at_once: bool = False
    # Whether what the first call left running ends before the second one is made.
    is_quiet_between: bool = True
    director: Director | None = field(default=None, init=False)

    @property
    def facts(self) -> None:
        return None

    async def __call__(self, stage: Stage, call: Call) -> None:
        self.director = director = Director(stage)
        roles = (SECOND, FIRST) if self.is_other_first else (FIRST, SECOND)
        mine, others = Making(director, call, roles[0]), Making(director, stage.calls[self.other], roles[1])
        director.counted = (mine, others)
        may_go = asyncio.get_running_loop().create_future()

        def arrive() -> None:
            if not self.is_other_first and others.task is None:
                others.start()
            elif self.is_other_first and not may_go.done():
                may_go.set_result(None)

        first = others if self.is_other_first else mine
        if self.is_at_once:
            stage.moments.append(Moment(f"{SECOND} starts", arrive))
        else:
            # The first call may wait for the second, which is then made before the first is over.
            director.once_it_rests(first, arrive)
            first.on_over = None if self.is_quiet_between else arrive
        stage.on_idle = director.stop
        with director.until_the_end():
            if self.is_other_first:
                others.start()
                await may_go
            await mine.make()
            await others.over()
            await stage.quiet()
        others.drop()


@dataclass
class ThreeCalls:
    """A call waits for the test's, and the same call is made once more just as the test's lets the first go on."""

    other: int
    order: str = IN_TURN[0]
    is_at_once: bool = False
    # Whether the first of them had to wait.
    facts: bool = field(default=False, init=False)
    director: Director | None = field(default=None, init=False)

    async def __call__(self, stage: Stage, call: Call) -> None:
        self.director = director = Director(stage)
        waiter, late = (Making(director, stage.calls[self.other], role) for role in (WAITER, LATE))
        opener = Making(director, call, OPENER)
        director.counted = (opener, waiter, late)

        async def wait() -> None:
            self.facts = not await director.ended_or_waits(waiter)

        made = {"w": wait, "o": opener.make, "l": late.make}
        stage.on_idle = director.stop
        with director.until_the_end():
            for letter in self.order:
                await made[letter]()
                if not self.is_at_once:
                    await stage.quiet()
            await stage.quiet()
        waiter.drop()


def look(rehearsal: Rehearsal, place: Place) -> Finding | None:
    """Make the place's calls at once; the first way they end that no order of making them one by one gives."""
    if place.is_built:
        return None
    found = _look_at_two(rehearsal, place)
    if found is None and place.other != place.at:
        found = _look_at_three(rehearsal, place)
    return found


def replay(rehearsal: Rehearsal, place: Place, words: list[str]) -> Finding | None:
    """What one schedule of this rule shows, as look() writes it."""
    if words[0] == THREE:
        return _look_at_three(rehearsal, place)
    is_other_first = words[1] == "other"
    choices = tuple(int(choice) for choice in words[2].split(",")) if len(words) > 2 else ()
    alone = _one_by_one(rehearsal, place)
    return None if alone is None else _judged(rehearsal, place, alone, choices, is_other_first=is_other_first)[0]


def _look_at_two(rehearsal: Rehearsal, place: Place) -> Finding | None:
    alone = _one_by_one(rehearsal, place)
    if alone is None:
        return None
    for is_other_first in (False, True) if place.other != place.at else (False,):
        waiting: deque[tuple[int, ...]] = deque([()])
        for _ in range(MAX_ORDERS):
            if not waiting:
                break
            choices = waiting.popleft()
            found, options = _judged(rehearsal, place, alone, choices, is_other_first=is_other_first)
            if found is not None:
                return found
            taken = (*choices, *(0 for _ in options[len(choices) :]))
            for at in range(len(choices), len(options)):
                waiting.extend((*taken[:at], other) for other in range(1, options[at]))
    return None


def _one_by_one(rehearsal: Rehearsal, place: Place) -> list[tuple[bool, End]] | None:
    """How the two calls end one after the other, and whether the other's was first; None when even that goes wrong."""
    found: list[tuple[bool, End]] = []
    for is_other_first in (False, True):
        for is_quiet_between in (True, False):
            scene = TwoCalls(place.other, is_other_first, is_quiet_between=is_quiet_between)
            played = rehearsal.play(place, scene)
            if played is None or played.end.is_unfaithful or played.end.is_broken:
                return None
            if any(answer.is_itself or answer.is_out_of_turn for answer in played.end.answers):
                return None
            found.append((is_other_first, played.end))
    return found


def _judged(
    rehearsal: Rehearsal,
    place: Place,
    alone: list[tuple[bool, End]],
    choices: tuple[int, ...],
    *,
    is_other_first: bool,
) -> tuple[Finding | None, tuple[int, ...]]:
    """Play one order of the two calls: what is wrong with how they end, and how many moments each choice had."""

    def play() -> Played | None:
        return rehearsal.play(place, TwoCalls(place.other, is_other_first, is_at_once=True), choices)

    played = play()
    if played is None:
        return None, ()
    if not _is_wrong(played.end, [end for _, end in alone]) or not rehearsal.is_certain(played, play):
        return None, played.options
    # Once more one by one, as an answer may hold an address or a time.
    again = _one_by_one(rehearsal, place)
    if again is None or {end.together for _, end in again} != {end.together for _, end in alone}:
        return None, played.options
    mine, others = played.end.answers
    first, second = (others, mine) if is_other_first else (mine, others)
    lines = [f"{FIRST}, {place.shown(is_other=is_other_first)}, {first.said}"]
    lines.append(f"{SECOND}, {place.shown(is_other=not is_other_first)}, {second.said}")
    lines += _in_turn(place, alone)
    if all(end.is_shared for _, end in alone) and not played.end.is_shared:
        lines.append("one after the other they get the same one, and here each gets its own")
    lines += rehearsal.told(played, f"{FIRST} starts")
    schedule = f"{TWO} {place.at} {place.other} {'other' if is_other_first else 'own'}"
    if any(choices):
        schedule += f" {','.join(map(str, choices))}"
    title = "Two calls at once end in a way that making them one after the other never does"
    return rehearsal.finding(place, title, lines, schedule), played.options


def _is_wrong(end: End, alone: list[End]) -> bool:
    """Whether the answers fit no order, though each is one the call gives in some order, or is something breaking."""
    if end.is_unfaithful or any(_is_like(end, other) for other in alone):
        return False
    # Where a call waits for the other one by one too, waiting says nothing, but for a lock that is never released.
    is_wait_new = not any(answer.is_waiting for other in alone for answer in other.answers)
    return all(
        (answer.is_waiting and (is_wait_new or answer.is_locked_out))
        or answer.is_broken
        or answer.shape in {other.answers[at].shape for other in alone}
        for at, answer in enumerate(end.answers)
    )


def _is_like(end: End, other: End) -> bool:
    """Whether two ends come to the same for the callers: which error a call gets is no matter."""
    return end.together == other.together or (
        any(answer.is_error for answer in end.answers)
        and all(
            one.shape == two.shape or (one.is_error and two.is_error)
            for one, two in zip(end.answers, other.answers, strict=True)
        )
    )


def _in_turn(place: Place, alone: list[tuple[bool, End]]) -> list[str]:
    """What the two calls give one after the other, one line for each way that ends."""
    lines: dict[object, str] = {}
    for is_other_first, end in alone:
        mine, others = end.answers
        first, second = (others, mine) if is_other_first else (mine, others)
        order = "" if place.at == place.other else f" with {place.shown(is_other=is_other_first)} first"
        # Not by what is said, which may hold the time of day.
        said = f"one after the other{order}: the first {first.said}, and the second {second.said}"
        lines.setdefault((order, first.shape, second.shape), said)
    return list(lines.values())


def _look_at_three(rehearsal: Rehearsal, place: Place) -> Finding | None:
    """Whether a call that waited and one that came late both get what only one of them may have."""

    def play() -> Played | None:
        played = rehearsal.play(place, ThreeCalls(place.other, is_at_once=True))
        return played if played is not None and played.facts else None

    played = play()
    if played is None:
        return None
    alone = []
    for order in IN_TURN:
        in_turn = rehearsal.play(place, ThreeCalls(place.other, order))
        if in_turn is None or in_turn.end.is_unfaithful or in_turn.end.is_broken:
            return None
        alone.append(in_turn.end)
    if not _is_wrong(played.end, alone) or not rehearsal.is_certain(played, play):
        return None
    opener, waiter, late = played.end.answers
    lines = [
        f"{WAITER}, {place.shown(is_other=True)}, {waiter.said}",
        f"{OPENER}, {place.shown(is_other=False)}, {opener.said}",
        f"{LATE}, {place.shown(is_other=True)} again as {OPENER} returns, {late.said}",
    ]
    ends = dict.fromkeys((end.answers[1].said, end.answers[2].said) for end in alone)
    lines += [f"one after the other: {WAITER} {waited}, and {LATE} {came}" for waited, came in ends]
    title = "A call that was waiting and one that came late end as they never do one after the other"
    return rehearsal.finding(place, title, lines, f"{THREE} {place.at} {place.other}")

"""A call that is stopped part way leaves nothing behind: what worked before it still works after.

A caller can give up on any call at any wait, by a timeout or as its own caller left, and what the call asks can fail.
Then the lock it took, the claim it made or the "in progress" it noted must be let go. So where a test calls an async
method, another user makes that call first and is stopped at one of its waits, and then the test goes on: its calls
must end as if the stopped call had never been made, or as if it had been made whole.

Only a call that gives the same after either says anything: one that may be made once, or that finds things changed by
the first, has its own reasons to end otherwise. A call that never ends is told in any case.
"""

from __future__ import annotations

import asyncio
import enum
from collections.abc import Coroutine
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from tla_py.scenes import Director, End, Making
from tla_py.stage import Call, Stage, acting

if TYPE_CHECKING:
    from tla_py.rehearsal import Finding
    from tla_py.rerun import Place, Played, Rehearsal

STOPPED = "stopped"
VERBS = (STOPPED,)
VICTIM, NEXT, AFTER = "the stopped call", "the next call", "the call after that"
FAILURE = "made to fail by tla-py"
NOT_BEGUN, ITS_TURN = "before it began", "while it waits its turn"
A_REAL_ANSWER = "an answer from outside"
# How many waits of one call it is stopped at.
MAX_WAITS = 6
# asyncio's own waits for a turn.
TURNS = ("asyncio/locks.py", "asyncio/queues.py")


class How(enum.StrEnum):
    """What becomes of the first call."""

    NEVER_MADE = "never made"
    WHOLE = "whole"
    # Given up before anyone waited for it: a plain def that returns a coroutine has done part of its work by then.
    UNSTARTED = "unstarted"
    CANCELLED = "cancelled"
    FAILED = "failed"
    # Cancelled just as the test's next call, which lets it go on, returns.
    LATE = "late"


# Done at any one of the call's waits.
STOPS = (How.CANCELLED, How.FAILED)


@dataclass
class Facts:
    """What became of the first call."""

    # Nothing more happened and it had not ended: it waits its turn.
    has_waited: bool = False
    # What it waited for when it was stopped, and whether that was a real answer and not a stand-in's.
    stopped_at: str = ""
    is_real: bool = False
    # It told its caller that it didn't do what it was asked.
    has_raised: bool = False
    # It opened the very object it was made on, which is its user's alone then.
    is_opening: bool = False


@dataclass
class Stopped:
    """Another user's call, stopped at one of its waits; then the test's own call, and the pair's other one again."""

    victim: int
    after: int | None
    how: How
    step: int = 0
    facts: Facts = field(default_factory=Facts, init=False)
    director: Director | None = field(default=None, init=False)
    _waits: int = field(default=0, init=False)
    _last: object = field(default=None, init=False)

    async def __call__(self, stage: Stage, call: Call) -> None:
        self.director = director = Director(stage)
        victim = Making(director, stage.calls[self.victim], VICTIM)
        after = [] if self.after is None else [Making(director, stage.calls[self.after], AFTER)]
        director.counted = (mine := Making(director, call, NEXT), *after)
        stage.on_idle = director.stop
        with director.until_the_end():
            if self.how is How.UNSTARTED:
                self._give_up(stage.calls[self.victim])
            elif self.how is not How.NEVER_MADE:
                if self.how in STOPS:
                    stage.interrupt = lambda is_real: self._interrupt(stage, victim, is_real=is_real)
                self.facts.has_waited = not await director.ended_or_waits(victim)
                stage.interrupt = None
                if self.how is How.CANCELLED and self.facts.has_waited:
                    # With a real server about, its answer may only be slow.
                    self.facts.is_real = asyncio.get_running_loop().has_sockets  # type: ignore[attr-defined]
                    self._cancel(victim, A_REAL_ANSWER if self.facts.is_real else ITS_TURN)
                await stage.quiet()
            await mine.make()
            if self.how is How.LATE and not victim.is_over:
                self._cancel(victim, ITS_TURN)
            for making in after:
                await stage.quiet()
                await making.make()
            await stage.quiet()
        self.facts.has_raised = self.how is How.UNSTARTED or isinstance(victim.gave, BaseException)
        self.facts.is_opening = victim.call.name.endswith("__aenter__") and victim.gave is victim.call.receiver
        victim.drop()

    def _give_up(self, call: Call) -> None:
        """Make the call and drop what it gives to wait for; a call that gives nothing of the kind is over already."""
        outer = acting.set(VICTIM)
        given = call.make()
        acting.reset(outer)
        if isinstance(given, Coroutine):
            given.close()
        elif isinstance(given, asyncio.Future):
            given.cancel()
        else:
            return
        self.facts.stopped_at = NOT_BEGUN

    def _cancel(self, victim: Making, stopped_at: str) -> None:
        self.facts.stopped_at = stopped_at
        victim.drop()

    def _interrupt(self, stage: Stage, victim: Making, *, is_real: bool) -> bool:
        """Stop the call if this is the wait to stop it at, and say whether it was."""
        task = victim.task
        if self.facts.stopped_at or task is None or task.done():
            return False
        waits_for = next((moment for moment in stage.moments if moment.role == VICTIM), None)
        if is_real:
            is_asleep = asyncio.get_running_loop().is_sleeping(VICTIM)  # type: ignore[attr-defined]
            is_elsewhere = waits_for is not None or is_asleep or _waits_its_turn(task)
            waits_for = None if is_elsewhere else task._fut_waiter  # type: ignore[attr-defined]
        if waits_for is None or waits_for is self._last:
            return False
        self._last = waits_for
        self._waits += 1
        # Only a plain future is an answer that can fail; a task it waits for goes its own way.
        can_stop = self.how is How.CANCELLED or not is_real or type(waits_for) is asyncio.Future
        if self._waits <= self.step or not can_stop:
            return False
        self.facts.is_real = is_real
        self.facts.stopped_at = A_REAL_ANSWER if is_real else waits_for.name
        if self.how is How.CANCELLED:
            # The answer still comes: a task the call started may be the one that waits for it.
            victim.drop()
        elif is_real:
            waits_for.set_exception(ConnectionError(FAILURE))
        else:
            waits_for.fail(ConnectionError(FAILURE))
            stage.moments.remove(waits_for)
        return True


def _waits_its_turn(task: asyncio.Task[None]) -> bool:
    """Whether it waits for a lock or a queue, and not for an answer."""
    waiting = task.get_coro()
    while hasattr(inner := getattr(waiting, "cr_await", None), "cr_code"):
        waiting = inner
    return waiting.cr_code.co_filename.endswith(TURNS)  # type: ignore[union-attr]


def look(rehearsal: Rehearsal, place: Place) -> Finding | None:
    """Stop either of the place's calls at each of its waits; the first time the calls after it show it."""
    for victim in dict.fromkeys((place.at, place.other)):
        is_other = victim != place.at
        # One place says it all of a call that leaves something behind.
        if place.name(is_other=is_other) in rehearsal.known or not place.can_repeat(is_other=is_other):
            continue
        ends = _ends(rehearsal, place, victim)
        if ends is None:
            continue
        for how in (*STOPS, How.UNSTARTED, *(How.LATE,) * (ends.has_waited and victim != place.at)):
            for step in range(MAX_WAITS if how in STOPS else 1):
                stopped_at, found = _judged(rehearsal, place, victim, ends, how, step)
                if found is not None:
                    return found
                if stopped_at in ("", ITS_TURN):
                    break
    return None


def replay(rehearsal: Rehearsal, place: Place, words: list[str]) -> Finding | None:
    """What one schedule of this rule shows, as look() writes it."""
    victim = place.other if words[1] == "other" else place.at
    ends = _ends(rehearsal, place, victim)
    return None if ends is None else _judged(rehearsal, place, victim, ends, How(words[2]), int(words[3]))[1]


@dataclass(frozen=True)
class _Ends:
    """How the calls after it end when the call is never made, and when it is made whole."""

    never: End
    whole: End
    # Made whole, it would wait for good.
    has_waited: bool


def _ends(rehearsal: Rehearsal, place: Place, victim: int) -> _Ends | None:
    never = rehearsal.play(place, Stopped(victim, _after(place), How.NEVER_MADE))
    whole = rehearsal.play(place, Stopped(victim, _after(place), How.WHOLE))
    if never is None or whole is None or never.end.is_unfaithful or whole.end.is_unfaithful:
        return None
    if whole.facts.is_opening:
        return None
    return _Ends(never.end, whole.end, whole.facts.has_waited)


def _is_steady(rehearsal: Rehearsal, place: Place, victim: int, ends: _Ends) -> bool:
    """Whether the calls end the same way again without the stopped one: an answer may hold an address or a time."""
    again = _ends(rehearsal, place, victim)
    return again is not None and (again.never.together, again.whole.together) == (
        ends.never.together,
        ends.whole.together,
    )


def _after(place: Place) -> int | None:
    return None if place.other == place.at else place.other


def _judged(
    rehearsal: Rehearsal, place: Place, victim: int, ends: _Ends, how: How, step: int
) -> tuple[str, Finding | None]:
    """Stop the call one way: what it was stopped at, and what the calls after it show, if anything."""

    def play() -> Played | None:
        return rehearsal.play(place, Stopped(victim, _after(place), how, step))

    played = play()
    if played is None:
        return "", None
    facts, is_other = played.facts, victim != place.at
    if not facts.stopped_at or not facts.has_raised:
        return facts.stopped_at, None

    def wrong_in(end: End) -> tuple[int, str] | None:
        return _what_is_wrong(facts, how, end, ends, again=int(is_other))

    wrong = wrong_in(played.end)
    if wrong is None or not rehearsal.is_certain(played, play) or not _is_steady(rehearsal, place, victim, ends):
        return facts.stopped_at, None
    if facts.is_real:
        # A lock on a real server runs out by itself: what the same wait alone brings about is no finding.
        waited = rehearsal.play(place, Stopped(victim, _after(place), How.NEVER_MADE), delay=played.seconds)
        if waited is None or wrong_in(waited.end) is not None:
            return facts.stopped_at, None
    lines = [f"{VICTIM}, {place.shown(is_other=is_other)}, {_stopped(facts, how)}"]
    for at, (answer, without) in enumerate(zip(played.end.answers, ends.never.answers, strict=True)):
        lines.append(f"{(NEXT, AFTER)[at]}, {place.shown(is_other=bool(at))}, {answer.said}")
        if wrong[0] == at:
            lines.append(f"if {VICTIM} is never made, it {without.said}")
    title = f"A call that is stopped part way leaves something behind: {(NEXT, AFTER)[wrong[0]]} {wrong[1]}"
    schedule = f"{STOPPED} {place.at} {place.other} {'other' if is_other else 'own'} {how} {step}"
    about = place.name(is_other=is_other)
    lines += rehearsal.paused(played)
    return facts.stopped_at, rehearsal.finding(place, title, lines, schedule, about=about)


def _stopped(facts: Facts, how: How) -> str:
    if how is How.FAILED:
        return f"fails as {facts.stopped_at} does"
    if facts.stopped_at in (NOT_BEGUN, ITS_TURN):
        return f"is cancelled {facts.stopped_at}"
    return f"is cancelled while it waits for {facts.stopped_at}"


def _what_is_wrong(facts: Facts, how: How, end: End, ends: _Ends, *, again: int) -> tuple[int, str] | None:
    """Which of the calls after it shows that the stopped call left something, and how; again is the same call's."""
    if end.is_unfaithful or any(FAILURE in answer.said for answer in end.answers):
        # It remembers the failure and says so, which is no secret.
        return None
    # One that only waited its turn has done nothing yet, so it can't have been made whole.
    has_waited = facts.stopped_at == ITS_TURN
    for at, (answer, never, whole) in enumerate(zip(end.answers, ends.never.answers, ends.whole.answers, strict=True)):
        if never.is_error or never.is_waiting or (answer.is_itself and not never.is_itself):
            # Not even without the stopped call does it work; or the object went back to being built, by its one user.
            continue
        is_usual = answer.shape == never.shape or (answer.shape == whole.shape and not has_waited)
        if answer.is_waiting and (not is_usual or (at == again and answer.is_locked_out)):
            # It told its caller it failed, so the caller asks again: the lock it holds, nobody will release.
            return at, "never ends"
        if is_usual or (never.shape != whole.shape and not has_waited):
            continue
        if facts.is_real and (how is How.FAILED or answer.is_cut_off):
            # A connection lost part way is best closed, and says so from then on.
            continue
        if how is How.FAILED and answer.is_refusal:
            # A circuit breaker's answer to a failure. What is left by mistake is left by a cancelled call too.
            continue
        return at, "fails" if answer.is_error else "gives something else"
    return None

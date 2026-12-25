"""What a step read and wrote of what tasks share, to tell steps whose order can't matter from the rest.

What a step wrote is known: the state's key, taken before and after it, says which parts of the state changed.
What Python code read isn't, so a step that ran any is taken to have read every variable and object there is.
A Redis command touches the keys the server saw it look up, when it is one that reads and writes nothing else.
Whether code read the clock is known, as it reads tla-py's.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum

from tla_py.determinism import TasksLookedAt, clock, streams
from tla_py.realcode import Access, noting_access
from tla_py.schedule import Fire, Start, Tick, Transition
from tla_py.task_keys import MODULE
from tla_py.tasks import EMPTY_SLOT, Holdings, Owner, Run


class Shared(Enum):
    """What tasks share that has no name of its own here."""

    OBJECTS = "what objects and stand-ins hold, but for stand-ins that tell their keys apart"
    CLOCK = "the clock"
    LOOP = "what the event loop lets run next"
    TASKS = "which tasks the code created and which have ended"
    # A step that writes one of them writes this too, for whoever reads all of them.
    ANY_VARIABLE = "some module variable"
    ANY_KEY = "some key of a stand-in"


# What only a reader of all of them reads: two steps that write two variables don't meet at it.
CATCH_ALL = frozenset({Shared.ANY_VARIABLE, Shared.ANY_KEY})


@dataclass(frozen=True)
class Variable:
    """A module variable, with what it holds."""

    name: str


@dataclass(frozen=True)
class Task:
    """A task's own state: its frames, and the future it waits on."""

    owner: Owner


@dataclass(frozen=True)
class Slot:
    """A place for a request in flight: a new one takes the first that is free."""

    number: int


@dataclass(frozen=True)
class Footprint:
    reads: frozenset[object] = frozenset()
    writes: frozenset[object] = frozenset()


def of_access(access: Access) -> Footprint:
    """What a block did to the keys of stand-ins, when it is known which it touched."""
    keys = frozenset(access.keys)
    reads = keys | {Shared.CLOCK} if access.reads_clock else keys
    return Footprint(reads, keys | {Shared.ANY_KEY} if access.is_write else frozenset())


NOTHING: frozenset[object] = frozenset()


class StepNote:
    """Watches a run take one step, to say afterwards what the step read and wrote."""

    def __init__(self, run: Run, transition: Transition) -> None:
        self.run = run
        self.transition = transition
        self.task = run.stepping(transition)
        self.runs_unseen_code = run.runs_unseen_code(transition)
        self.reads_clock = isinstance(transition, Tick)
        self.held = run.holdings
        self.watchers = self._watchers()
        self.looks_at_tasks = False
        # The random streams it drew from, by name.
        self.drawn: set[str] = set()

    @contextmanager
    def watching(self) -> Iterator[Access]:
        clock.is_read, TasksLookedAt.is_read, before = False, False, streams.drawn()
        with noting_access() as access:
            yield access
        # A call that starts a task is that task's first step.
        self.task = self.task or self.run.started()
        self.reads_clock |= clock.is_read and self.runs_unseen_code
        self.looks_at_tasks = TasksLookedAt.is_read
        after = streams.drawn()
        self.drawn = {name for name in {*before, *after} if before.get(name) != after.get(name)}

    def footprint(self, access: Access, before: tuple[object, ...], after: tuple[object, ...]) -> Footprint:
        """What the step read and wrote, given the state's key on either side of it, the later one just taken."""
        own = {Task(self.task.owner)} if self.task is not None else set()
        touched = of_access(access)
        reads, writes = set(touched.reads), set(touched.writes)
        if self.runs_unseen_code:
            reads |= {Shared.OBJECTS, Shared.ANY_VARIABLE, Shared.TASKS}
        if self.reads_clock:
            reads.add(Shared.CLOCK)
        if isinstance(self.transition, Tick | Fire):
            writes.add(Shared.CLOCK)
        if isinstance(self.transition, Start):
            reads |= {Slot(number) for number in range(1, self.run.max_tasks + 1)}
        else:
            # What a new task holds is nobody's yet.
            reads |= own
            writes |= own
        # A write to a key also tells whoever watches it, so to start or to stop watching one is to touch it.
        reads |= {place[:-1] for place in self.watchers ^ self._watchers()}
        writes |= self._changed(before, after) - own
        writes |= self._changed_unseen(self.held, self.run.holdings)
        return Footprint(frozenset(reads), frozenset(writes))

    def _watchers(self) -> frozenset[tuple[object, ...]]:
        return frozenset() if self.run.environment is None else self.run.environment.watchers()

    def _changed(self, before: tuple[object, ...], after: tuple[object, ...]) -> set[object]:
        """What is different, but for the keys of stand-ins that tell theirs apart."""
        module, tasks, stand_ins, children, *_ = zip(before, after, strict=True)
        found: set[object] = set()
        names = self.run.model.state_names
        for index in _different(*module):
            found |= {Variable(names[index]), Shared.ANY_VARIABLE, Shared.OBJECTS}
        if any(index not in self.run.keyed_stand_ins for index in _different(*stand_ins)):
            found.add(Shared.OBJECTS)
        found |= {Task(index + 1) for index in _different(*tasks)}
        found |= {Slot(index + 1) for index in _different(*tasks) if EMPTY_SLOT in (tasks[0][index], tasks[1][index])}
        was, now = map(dict, children)  # type: ignore[call-overload]
        found |= {Task(name) for name in was.keys() | now.keys() if was.get(name) != now.get(name)}
        if was.keys() != now.keys():
            found.add(Shared.TASKS)
        if self.drawn - ({self.task.name} if self.task is not None else set()):
            # Another task's stream, or the count time-ordered ids share.
            found.add(Shared.OBJECTS)
        return found

    def _changed_unseen(self, before: Holdings, after: Holdings) -> set[object]:
        """What the step may have changed though the key looks the same.

        An object only tasks hold is in the key of one of them, so a change in it could pass for that one's own. And
        a step can put an equal object in the place of another: that shows only in who holds which of the two.
        """
        owner = None if self.task is None else self.task.owner
        took_hold = after.get(owner, NOTHING) - before.get(owner, NOTHING)  # type: ignore[arg-type]
        others = {other for other in {*before, *after} - {owner} if before.get(other) != after.get(other)}
        others |= _sharing(before, owner) | _sharing(after, owner)
        return {Shared.OBJECTS, *map(Task, others)} if took_hold or others else set()


def _different(before: tuple[object, ...], after: tuple[object, ...]) -> list[int]:
    return [index for index, (was, now) in enumerate(zip(before, after, strict=True)) if was != now]


def _sharing(held: Holdings, owner: Owner | None) -> set[Owner]:
    """The tasks that hold an object a task holds too and that is in no module variable or stand-in."""
    mine = {place for place in held.get(owner, NOTHING) if place[0] != MODULE}  # type: ignore[arg-type, index]
    first = {place[0] for place in mine}  # type: ignore[index]
    others = {other for other, places in held.items() if any(place[0] == owner or place in mine for place in places)}  # type: ignore[index]
    return (first | others) - {owner}  # type: ignore[return-value]

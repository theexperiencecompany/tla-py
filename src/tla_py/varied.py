"""Change what the tests pass a little at a time, and keep the calls that do something no earlier call did.

A test passes "rgb(1, 2, 3)"; "rgb()" is one deletion away from it, and no list of sample strings holds either. A
change is kept when it runs a line no call has run or ends in an error of its own, and the next is made from it.
"""

import bisect
import contextlib
import random
import re
import sys
import time
import types
from collections.abc import Callable, Iterator, Sequence

from tla_py.outside import is_project_file

# sys.monitoring gives 0 to 2 and 5 to debuggers, coverage, profilers and optimizers; the recorder has 4.
TOOL = 3
LINE = sys.monitoring.events.LINE
# How many changes of one function's inputs are tried, at least and for each call they start from; how many in a row may
# show nothing new; and how many are kept.
TRIED = 1_000
TRIED_EACH = 40
FRUITLESS = 300
FRUITLESS_EACH = 12
KEPT = 30
# How many calls are made again with one argument emptied, which is what code forgets most.
EMPTIED = 24
# Calls that wait, for a timeout say, may not hold a function's turn up longer than this.
VARY_SECONDS = 5.0
WORDS = re.compile(r"\w+|\s+|[^\w\s]")
PAIRS = {"(": ")", "[": "]", "{": "}", "<": ">", '"': '"', "'": "'"}
MARKS = (" ", "\t", "\n", "\\", "/", ".", ",", "%", "'", '"', "-", "(", ")", "0", "é", "\ufeff")
# No large ones: a list that long fills the memory in one step, which nothing can interrupt.
INTEGERS = (0, -1, 1, 10, 1_000)
FLOATS = (0.0, -0.0, 1e-7, 0.1, 1e21)

Arguments = tuple[object, ...]


class UnusableError(Exception):
    """Raised by the call given to variations for one that can't be made at all: it is neither kept nor changed."""


def variations(name: str, seen: Sequence[Arguments], call: Callable[[Arguments], object | None]) -> list[Arguments]:
    """The calls seen that between them run every line the seen ones do, then the changed ones worth keeping.

    call makes one call and tells how it failed, if it did.
    """
    choose = random.Random(name)  # noqa: S311 - the same changes on every run, not a secret
    pool: list[Arguments] = []
    failures: set[object] = set()

    def is_news(arguments: Arguments) -> bool:
        lines.clear()
        try:
            failure = call(arguments)
        except UnusableError:
            return False
        if not lines and failure in failures:
            return False
        failures.add(failure)
        pool.append(arguments)
        return True

    with _new_lines() as lines:
        for arguments in seen:
            is_news(arguments)
        most, ends = len(pool) + KEPT, time.monotonic() + VARY_SECONDS
        for arguments in pool[:EMPTIED]:
            for position, value in enumerate(arguments):
                if type(value) in EMPTY and value:
                    is_news((*arguments[:position], type(value)(), *arguments[position + 1 :]))
        tries, patience = max(TRIED, TRIED_EACH * len(pool)), max(FRUITLESS, FRUITLESS_EACH * len(pool))
        fruitless = 0
        for _ in range(tries if any(map(_can_vary, pool)) else 0):
            if fruitless == patience or len(pool) >= most or time.monotonic() > ends:
                break
            fruitless = 0 if is_news(_changed(choose.choice(pool), pool, choose)) else fruitless + 1
    return pool


@contextlib.contextmanager
def _new_lines() -> Iterator[set[tuple[str, int]]]:
    """Collect the project's lines as each runs for the first time inside the block."""
    monitoring = sys.monitoring
    found: set[tuple[str, int]] = set()

    def ran(code: types.CodeType, line: int) -> object:
        if is_project_file(code.co_filename):
            found.add((code.co_filename, line))
        return monitoring.DISABLE

    monitoring.use_tool_id(TOOL, "tla-py variations")
    monitoring.register_callback(TOOL, LINE, ran)
    monitoring.restart_events()
    monitoring.set_events(TOOL, LINE)
    try:
        yield found
    finally:
        monitoring.set_events(TOOL, 0)
        monitoring.register_callback(TOOL, LINE, None)
        monitoring.free_tool_id(TOOL)


def _changed(arguments: Arguments, pool: Sequence[Arguments], choose: random.Random) -> Arguments:
    """The arguments with one of them changed, or taken from another call."""
    places = [position for position, value in enumerate(arguments) if _can_vary((value,))]
    position = choose.choice(places or range(len(arguments)))
    value = arguments[position]
    other = choose.choice(pool)[position]
    # Another call's value only where it is of the same kind: values of two tests seldom fit together otherwise.
    borrows = type(other) is type(value) and choose.random() < 0.25
    value = other if borrows else _vary(value, choose)
    return (*arguments[:position], value, *arguments[position + 1 :])


def _can_vary(values: Sequence[object]) -> bool:
    # By exact type: a class built on one may run code of its own when it is read.
    return any(type(value) in _SCALARS or (type(value) in _HOLDERS and len(value)) for value in values)  # type: ignore[arg-type]


def _vary(value: object, choose: random.Random) -> object:
    """A value of the same type, one small change away."""
    kind = type(value)
    if kind is bool:
        return not value
    if kind is int:
        return choose.choice((*INTEGERS, value + 1, value - 1, -value))  # type: ignore[operator]
    if kind is float:
        whole = float(int(value)) if abs(value) < 2**53 else 0.0  # type: ignore[arg-type, call-overload]
        return choose.choice((*FLOATS, -value, value * 1000, whole))  # type: ignore[operator]
    if kind is str:
        return _vary_text(value, choose)  # type: ignore[arg-type]
    if kind is bytes:
        return _vary_text(value.decode("latin-1"), choose).encode("latin-1", "replace")  # type: ignore[attr-defined]
    if kind in (list, tuple):
        return kind(_vary_items(list(value), choose))  # type: ignore[call-overload, call-arg]
    if kind is dict:
        return dict(_vary_items(list(value.items()), choose, _vary_pair))  # type: ignore[attr-defined, call-overload]
    if kind in (set, frozenset) and all(type(member) in _SCALARS for member in value):  # type: ignore[attr-defined]
        members = sorted(value, key=repr)  # type: ignore[call-overload]
        return kind(members[: choose.randrange(len(members))]) if members else value  # type: ignore[call-arg]
    return value


def _vary_pair(pair: object, choose: random.Random) -> object:
    key, value = pair  # type: ignore[misc]
    return key, _vary(value, choose)


def _vary_text(text: str, choose: random.Random) -> str:
    """Drop, repeat or add words and marks, empty a pair of brackets or quotes, or cut the text short."""
    words = WORDS.findall(text)
    if not words:
        return choose.choice(MARKS)
    start = choose.randrange(len(words))
    end = choose.randrange(start, len(words)) + 1
    pairs = _pairs(words)
    match choose.randrange(7 if pairs else 6):
        case 6:
            opened, closed = choose.choice(pairs)
            return "".join(words[: opened + 1] + words[closed:])
        case 0:
            return "".join(words[:start] + words[end:])
        case 1:
            return "".join(words[:start] + words[start:end] * 2 + words[end:])
        case 2:
            return "".join([*words[:start], choose.choice(MARKS), *words[start:]])
        case 3:
            return "".join([*words[:start], choose.choice(MARKS), *words[start + 1 :]])
        case 4:
            return text[: choose.randrange(len(text))]
        case _:
            return "".join([*words[:start], choose.choice(words), *words[start + 1 :]])


def _pairs(words: list[str]) -> list[tuple[int, int]]:
    """Where each bracket or quote that holds something opens and closes."""
    closings: dict[str, list[int]] = {closing: [] for closing in PAIRS.values()}
    for position, word in enumerate(words):
        if word in closings:
            closings[word].append(position)
    found = []
    for opened, word in enumerate(words):
        later = closings[PAIRS[word]] if word in PAIRS else []
        closed = bisect.bisect_left(later, opened + 2)
        if closed < len(later):
            found.append((opened, later[closed]))
    return found


def _vary_items(
    items: list[object], choose: random.Random, vary: Callable[[object, random.Random], object] = _vary
) -> list[object]:
    if not items:
        return items
    position = choose.randrange(len(items))
    match choose.randrange(4):
        case 0:
            return items[:position] + items[position + 1 :]
        case 1:
            return []
        case 2:
            return [*items, items[position]]
        case _:
            return [*items[:position], vary(items[position], choose), *items[position + 1 :]]


_HOLDERS = frozenset({list, tuple, dict, set, frozenset})
_SCALARS = frozenset({bool, int, float, str, bytes})
EMPTY = _HOLDERS | _SCALARS - {bool}

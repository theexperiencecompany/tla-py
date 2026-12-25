"""Put a graph of objects back as it was, in place, so every name and object that shares one still does."""

import functools
import io
import logging
import re
import types
from collections import OrderedDict, deque
from collections.abc import Callable, Iterable

from tla_py.fingerprint import (
    BUILT_IN,
    NOT_INSTANCES,
    NOTHING,
    PLAIN_TYPES,
    VALUE_TYPES,
    instance_slots,
    slots_filled,
    stored,
    stream_state,
)

# Not state themselves, but what they hold may be.
HOLDERS = (types.MethodType, functools.partial)
# What never changes, or shows every change by what it holds; an empty one holds nothing yet.
_SEEN_THROUGH = (
    *PLAIN_TYPES, *VALUE_TYPES, *BUILT_IN, type(None), type(...), re.Pattern, range, slice, bytearray, logging.Logger
)  # fmt: skip


class Snapshot:
    """What every changeable object reachable from some values held when this was made.

    It keeps the objects themselves and not copies: restoring refills each one, so what was shared stays shared
    and an object made since is simply no longer reachable.
    """

    def __init__(self, roots: Iterable[object]) -> None:
        self.nodes: dict[int, object] = {}
        self._refills: list[Callable[[], None]] = []
        self._held: list[tuple[Callable[[], list[object]], list[object]]] = []
        # Whether everything in reach is of a kind whose changes show: an iterator moves on and looks the same.
        self._is_all_seen = True
        pending = list(roots)
        while pending:
            value = pending.pop()
            if id(value) in self.nodes or (isinstance(value, NOT_INSTANCES) and not isinstance(value, HOLDERS)):
                continue
            children, refills = _contents(value)
            self._is_all_seen &= bool(children or refills) or isinstance(value, _SEEN_THROUGH) or type(value) is object
            if children or refills:
                self.nodes[id(value)] = value
                self._refills += refills
                pending += children
            if refills:
                self._held.append((functools.partial(_changeable, value), _changeable(value)))

    def is_unchanged(self) -> bool:
        """Whether every object surely holds the very same things: quick, where comparing contents reads them all."""
        if not self._is_all_seen:
            return False
        for read, held in self._held:
            now = read()
            if len(now) != len(held) or any(one is not other for one, other in zip(now, held, strict=True)):
                return False
        return True

    def restore(self) -> None:
        """Put everything back; what can't be, a file whose buffer is in use say, is raised after all the rest is."""
        failed: Exception | None = None
        for refill in self._refills:
            try:
                refill()
            except Exception as error:  # noqa: BLE001 - whichever it is, the others must still go back
                failed = failed or error
        if failed is not None:
            raise failed


def _contents(value: object) -> tuple[list[object], list[Callable[[], None]]]:
    """The objects a value holds, and how to make it hold exactly those again."""
    children: list[object] = []
    refills: list[Callable[[], None]] = []
    if isinstance(value, dict):
        pairs = list(value.items())
        children += [item for pair in pairs for item in pair]
        refills.append(lambda: _refill_dict(value, pairs))
    elif isinstance(value, list | bytearray):
        items = list(value)
        children += items
        base = list if isinstance(value, list) else bytearray
        refills.append(lambda: base.__setitem__(value, slice(None), items))  # type: ignore[arg-type, index]
    elif isinstance(value, set):
        members = set(value)
        children += members
        refills.append(lambda: _refill(set, value, members))
    elif isinstance(value, deque):
        entries = list(value)
        children += entries
        refills.append(lambda: _refill(deque, value, entries))
    elif isinstance(value, tuple | frozenset):
        children += value
    elif isinstance(value, types.MethodType):
        children.append(value.__self__)
    elif isinstance(value, functools.partial):
        children += [value.func, *value.args, value.keywords]
    elif isinstance(value, io.BytesIO | io.StringIO) and (state := stream_state(value)) is not None:
        refills.append(lambda: _refill_stream(value, state))
    # The attributes themselves, past any __setattr__ of the class: a frozen or validating one must go back too.
    attributes = stored(value, "__dict__")
    if isinstance(attributes, dict):
        held = dict(attributes)
        children += held.values()
        refills.append(lambda: _refill(dict, attributes, held))
    slots = instance_slots(value)
    if slots:
        filled = slots_filled(value)
        children += filled.values()
        refills.append(lambda: _refill_slots(value, slots, filled))
    return children, refills


def _changeable(value: object) -> list[object]:
    """Everything in a value that a change in place would replace, in order."""
    found: list[object] = []
    if isinstance(value, dict):
        # An OrderedDict moves a key to the end in an order of its own.
        items = OrderedDict.items(value) if isinstance(value, OrderedDict) else dict.items(value)
        found += [item for pair in items for item in pair]
    elif isinstance(value, list | set | deque):
        found += value
    elif isinstance(value, bytearray):
        found.append(bytes(value))
    elif isinstance(value, io.BytesIO | io.StringIO):
        found.append(stream_state(value))
    attributes = stored(value, "__dict__")
    if isinstance(attributes, dict):
        found += [item for pair in attributes.items() for item in pair]
    return found + [stored(value, name) for name in instance_slots(value)]


def _refill(base: type[set] | type[deque] | type[dict], value: object, held: object) -> None:
    """Empty and fill a container with its built-in type's own methods, whatever its class overrides."""
    base.clear(value)  # type: ignore[arg-type]
    fill = base.extend if base is deque else base.update  # type: ignore[union-attr]
    fill(value, held)  # type: ignore[arg-type]


def _refill_dict(value: dict[object, object], pairs: list[tuple[object, object]]) -> None:
    # An OrderedDict keeps its order beside the dict, which only its own methods update.
    base = OrderedDict if isinstance(value, OrderedDict) else dict
    base.clear(value)  # type: ignore[arg-type]
    for key, item in pairs:
        base.__setitem__(value, key, item)  # type: ignore[index]


def _refill_stream(value: io.BytesIO | io.StringIO, held: tuple[object, ...]) -> None:
    # One closed since can't be opened again; its key says it changed.
    if stream_state(value) not in (held, None):
        built_in = io.BytesIO if isinstance(value, io.BytesIO) else io.StringIO
        built_in.__setstate__(value, (*held, None))  # type: ignore[arg-type]


def _refill_slots(value: object, slots: list[str], filled: dict[str, object]) -> None:
    for name in slots:
        if name in filled:
            object.__setattr__(value, name, filled[name])
        elif stored(value, name) is not NOTHING:
            object.__delattr__(value, name)

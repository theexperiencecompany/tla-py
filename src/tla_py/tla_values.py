"""TLA+ values as TLC prints them: read TLC's text into Python values, and print Python values as TLA+.

Sequences read as tuples, sets as frozensets, records and functions as Function (an immutable,
hashable mapping, so a set of records is still a set), model values as ModelValue.
"""

import enum
import json
import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass

IDENTIFIER = re.compile(r"[A-Za-z_]\w*")
TOKEN = re.compile(
    r'\s*(?:(?P<string>"(?:[^"\\]|\\.)*")|(?P<number>-?\d+)|(?P<word>[A-Za-z_]\w*)'
    r"|(?P<punct><<|>>|\|->|/\\|:>|@@|\.\.|[\[\](){},=]))"
)
CLOSERS = {"<<": ">>", "{": "}", "[": "]", "(": ")"}
# How a TLA+ string literal spells these characters; it holds every other one raw.
STRING_ESCAPES = str.maketrans({"\\": "\\\\", '"': '\\"', "\t": "\\t", "\n": "\\n", "\x0c": "\\f", "\r": "\\r"})


class TlaValueError(ValueError):
    """The text is not a TLA+ value TLC prints, or the Python value has no TLA+ form."""


@dataclass(frozen=True)
class ModelValue:
    """A TLC model value: a constant that equals only itself."""

    name: str


class Function(Mapping[object, object]):
    """A TLA+ record or function: an immutable mapping that can be a member of a set."""

    __slots__ = ("_items",)

    def __init__(self, items: Mapping[object, object] | Iterable[tuple[object, object]] = ()) -> None:
        self._items = dict(items)

    def __getitem__(self, key: object) -> object:
        return self._items[key]

    def __iter__(self) -> Iterator[object]:
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)

    def __hash__(self) -> int:
        return hash(frozenset(self._items.items()))

    def __repr__(self) -> str:
        return f"Function({self._items!r})"


def parse_value(text: str) -> object:
    """Read one value TLC printed, such as <<1, "a">> or [count |-> 0]."""
    tokens = _tokenize(text)
    value, position = _parse(tokens, 0)
    if position != len(tokens):
        raise TlaValueError(f"unexpected {tokens[position]!r} after a value in: {text}")
    return value


def read_state(text: str) -> dict[str, object]:
    """Read a state TLC printed, as "x = 1" or "/\\ x = 1 /\\ y = 2", into each variable's value."""
    tokens = _tokenize(text)
    values: dict[str, object] = {}
    position = 0
    while position < len(tokens):
        if tokens[position] == "/\\":
            position += 1
        if position + 1 >= len(tokens) or tokens[position + 1] != "=":
            raise TlaValueError(f"can't read TLC's state: {text}")
        name = tokens[position]
        values[name], position = _parse(tokens, position + 2)
    return values


def format_value(value: object) -> str:
    """Print a value as TLA+ text: the inverse of parse_value, and how tla-py shows Python state as TLA+."""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return f'"{value.translate(STRING_ESCAPES)}"'
    if isinstance(value, ModelValue):
        return value.name
    if isinstance(value, enum.Enum):
        return f"{type(value).__name__}.{value.name}"
    if value is None:
        return "None"
    if isinstance(value, list | tuple):
        return f"<<{', '.join(format_value(item) for item in value)}>>"
    if isinstance(value, set | frozenset):
        return f"{{{', '.join(sorted(format_value(item) for item in value))}}}"
    if isinstance(value, Mapping):
        if not value:
            return "<<>>"
        if all(isinstance(key, str) and IDENTIFIER.fullmatch(key) for key in value):
            return f"[{', '.join(f'{key} |-> {format_value(item)}' for key, item in value.items())}]"
        return f"({' @@ '.join(f'{format_value(key)} :> {format_value(item)}' for key, item in value.items())})"
    raise TlaValueError(f"{type(value).__name__} has no TLA+ form: {value!r}")


def _tokenize(text: str) -> list[str]:
    tokens = []
    position = 0
    text = text.rstrip()
    while position < len(text):
        match = TOKEN.match(text, position)
        if match is None:
            raise TlaValueError(f"can't read TLC's value at: {text[position : position + 60]}")
        tokens.append(match.group(match.lastgroup or ""))
        position = match.end()
    return tokens


def _parse(tokens: list[str], position: int) -> tuple[object, int]:
    if position >= len(tokens):
        raise TlaValueError("TLC's value ended early")
    value, position = _parse_atom(tokens, position)
    if position < len(tokens) and tokens[position] == "..":
        high, position = _parse_atom(tokens, position + 1)
        if not isinstance(value, int) or not isinstance(high, int):
            raise TlaValueError(f"an interval needs integer bounds, not {value!r}..{high!r}")
        return frozenset(range(value, high + 1)), position
    return value, position


def _token(tokens: list[str], position: int) -> str:
    if position >= len(tokens):
        raise TlaValueError("TLC's value ended early")
    return tokens[position]


def _parse_atom(tokens: list[str], position: int) -> tuple[object, int]:
    lexeme = tokens[position]
    if lexeme.startswith('"'):
        return json.loads(lexeme, strict=False), position + 1
    if lexeme.lstrip("-").isdigit():
        return int(lexeme), position + 1
    if lexeme in ("TRUE", "FALSE"):
        return lexeme == "TRUE", position + 1
    if IDENTIFIER.fullmatch(lexeme):
        return ModelValue(lexeme), position + 1
    if lexeme not in CLOSERS:
        raise TlaValueError(f"can't read TLC's value starting with {lexeme}")
    closer = CLOSERS[lexeme]
    position += 1
    items: list[object] = []
    pairs: list[tuple[object, object]] = []
    while _token(tokens, position) != closer:
        if lexeme == "[":
            key = tokens[position]
            if _token(tokens, position + 1) != "|->":
                raise TlaValueError(f"expected |-> after record field {key}")
            item, position = _parse(tokens, position + 2)
            pairs.append((key, item))
        elif lexeme == "(":
            key, position = _parse(tokens, position)
            if (separator := _token(tokens, position)) != ":>":
                raise TlaValueError(f"expected :> in a function, not {separator}")
            item, position = _parse(tokens, position + 1)
            pairs.append((key, item))
        else:
            item, position = _parse(tokens, position)
            items.append(item)
        if _token(tokens, position) in (",", "@@"):
            position += 1
    position += 1
    if lexeme == "<<":
        return tuple(items), position
    if lexeme == "{":
        return frozenset(items), position
    return Function(pairs), position

"""Strings that match a regular expression, for a str field whose pattern none of tla-py's strings meets.

Walks the parsed pattern: each alternative of a branch, each repeat at its minimum (at least once
when it may), one character from each class. At most MAX_EXAMPLES strings; each one is checked
against the pattern by the caller, so a construct this walk gets wrong only loses an example.
"""

import itertools
import re
import string
from re import _constants as constants  # type: ignore[attr-defined]
from re import _parser as parser  # type: ignore[attr-defined]

MAX_EXAMPLES = 3
CANDIDATES = string.ascii_lowercase + string.digits + string.ascii_uppercase + "_-.@ :/"
CATEGORY_EXAMPLES = {
    constants.CATEGORY_DIGIT: "0",
    constants.CATEGORY_NOT_DIGIT: "a",
    constants.CATEGORY_WORD: "a",
    constants.CATEGORY_NOT_WORD: "-",
    constants.CATEGORY_SPACE: " ",
    constants.CATEGORY_NOT_SPACE: "a",
}


def examples(pattern: str) -> list[str]:
    """Up to MAX_EXAMPLES strings the walk builds for pattern; empty when it can't parse it."""
    try:
        tree = parser.parse(pattern)
    except re.error:
        return []
    return _sequence(list(tree))[:MAX_EXAMPLES]


def _sequence(items: list[tuple[object, object]]) -> list[str]:
    results = [""]
    for item in items:
        options = _item(item)
        if not options:
            return []
        results = [prefix + option for prefix, option in itertools.product(results, options)][:MAX_EXAMPLES]
    return results


def _item(item: tuple[object, object]) -> list[str]:
    kind, value = item
    if kind is constants.LITERAL:
        return [chr(value)]  # type: ignore[arg-type]
    if kind is constants.NOT_LITERAL:
        return [next(char for char in CANDIDATES if ord(char) != value)]
    if kind is constants.ANY:
        return ["a"]
    if kind is constants.IN:
        char = _class_member(value)  # type: ignore[arg-type]
        return [char] if char is not None else []
    if kind is constants.BRANCH:
        return [option for branch in value[1] for option in _sequence(list(branch))][:MAX_EXAMPLES]  # type: ignore[index]
    if kind is constants.SUBPATTERN:
        return _sequence(list(value[-1]))  # type: ignore[index]
    if kind in (constants.MAX_REPEAT, constants.MIN_REPEAT, constants.POSSESSIVE_REPEAT):
        low, high, body = value  # type: ignore[misc]
        count = low if low > 0 or high == 0 else 1
        return _sequence(list(body) * count)
    if kind in (constants.AT, constants.ASSERT, constants.ASSERT_NOT):
        return [""]
    return []


def _class_member(items: list[tuple[object, object]]) -> str | None:
    """One character a [...] class matches."""
    negated = bool(items) and items[0][0] is constants.NEGATE
    members = set()
    for kind, value in items[1:] if negated else items:
        if kind is constants.LITERAL:
            members.add(chr(value))  # type: ignore[arg-type]
        elif kind is constants.RANGE:
            low, high = value  # type: ignore[misc]
            members |= {chr(code) for code in range(low, min(high, low + 200) + 1)}
        elif kind is constants.CATEGORY and value in CATEGORY_EXAMPLES:
            members |= {char for char in CANDIDATES if re.fullmatch(_category_regex(value), char)}
    if negated:
        return next((char for char in CANDIDATES if char not in members), None)
    return next((char for char in CANDIDATES if char in members), min(members) if members else None)


def _category_regex(category: object) -> str:
    return {
        constants.CATEGORY_DIGIT: r"\d",
        constants.CATEGORY_NOT_DIGIT: r"\D",
        constants.CATEGORY_WORD: r"\w",
        constants.CATEGORY_NOT_WORD: r"\W",
        constants.CATEGORY_SPACE: r"\s",
        constants.CATEGORY_NOT_SPACE: r"\S",
    }[category]

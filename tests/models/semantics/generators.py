"""Generators used up at once: for loops (which see the items, then the error raised after them),
comprehensions, list(), ''.join(), yield from, and a class whose __iter__ is a generator."""

from typing import Literal


def _upto(n: int):
    for i in range(n):
        if i == 2:
            raise ValueError("too far")
        yield i


def _letters(word: str):
    yield from word
    yield "!"


class Row:
    def __init__(self, first: int, second: int) -> None:
        self.first = first
        self.second = second

    def __iter__(self):
        yield self.first
        yield self.second


seen = 0
text = ""
errors = 0


def count(n: Literal[1, 3]) -> None:
    global seen, errors
    if errors > 0 or seen > 4:
        return
    try:
        for i in _upto(n):
            seen += i + 1
    except ValueError:
        errors += 1


def spell(word: Literal["ab", ""]) -> None:
    global text
    joined = "".join(_letters(word)) + str(len([c for c in _letters(word) if c != "!"]))
    if joined == text:
        return
    text = joined + str(sum(tuple(Row(len(word), 1))))


def seen_is_small() -> bool:
    return seen <= 4


def text_is_known() -> bool:
    return text in ("", "!02", "ab!23")

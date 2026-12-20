"""Special methods run where Python runs them: ==, !=, len, bool, in, [], str, repr, f-strings, and __slots__."""

from typing import Literal


class Pair:
    __slots__ = ("left", "right")

    def __init__(self, left: int, right: int) -> None:
        self.left = left
        self.right = right

    def __eq__(self, other: object) -> bool:
        if isinstance(other, tuple):
            return (self.left, self.right) == other
        if isinstance(other, Pair):
            return self.left == other.left and self.right == other.right
        return super().__eq__(other)

    def __len__(self) -> int:
        return 2 if self.right else 1

    def __contains__(self, item: object) -> bool:
        return item == self.left or item == self.right

    def __getitem__(self, index: int) -> int:
        return (self.left, self.right)[index]

    def __repr__(self) -> str:
        return f"Pair({self.left}, {self.right})"


class Flag:
    def __init__(self, on: bool) -> None:
        self.on = on

    def __bool__(self) -> bool:
        return self.on

    def __ne__(self, other: object) -> bool:
        return not isinstance(other, Flag) or other.on != self.on

    def __str__(self) -> str:
        return "on" if self.on else "off"


pair = Pair(0, 0)
flag = Flag(False)
seen = ""
steps = 0


def make(left: Literal[0, 1], right: Literal[0, 1]) -> None:
    global pair, steps
    if steps >= 2:
        return
    steps += 1
    pair = Pair(left, right)


def toggle() -> None:
    global flag, steps
    if steps >= 2:
        return
    steps += 1
    flag = Flag(not bool(flag))


def describe() -> None:
    global seen
    shown = str(flag) + repr(pair)
    text = f"{pair!r} {flag} {shown} {len(pair)} {1 in pair} {pair[1]} {type(pair) is Pair}"
    if text == seen:
        return
    seen = text


def eq_agrees_with_tuples() -> bool:
    return (pair == (pair.left, pair.right)) and (pair != (pair.left, pair.right)) is False and pair == pair


def flag_differs_from_others() -> bool:
    return flag != 0 and (flag != flag) is False


def never_both_set() -> bool:
    return not (bool(flag) and pair == (1, 1) and "1, 1" in seen)

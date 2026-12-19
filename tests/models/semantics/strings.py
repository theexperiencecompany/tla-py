"""String methods, slicing, formatting, sorting with keys and iterators, checked against Python."""

from typing import Literal

Word = Literal[" a b ", "x,y", "Hello", "a-1"]

text = ""
parts: list[str] = []
count = 0


def act(w: Word) -> None:
    global text, parts, count
    text = w.strip().lower()
    parts = sorted(text.replace("-", ",").split(","), key=len, reverse=True)
    count = len(f"{w!r}:{len(parts):>3}") + ("x" in w) + w.find("l")
    if text.startswith(("a", "h")) and text[1:] == "b"[0:]:
        count += 1
    for index, part in enumerate(reversed(parts)):
        count = (count + index * len(part)) % 7


def shout() -> None:
    global text
    if text and not text.isupper():
        text = f"{text.upper()[::-1]}!"


def invariant() -> bool:
    return count < 20 and ", ".join(parts) != "x, y"

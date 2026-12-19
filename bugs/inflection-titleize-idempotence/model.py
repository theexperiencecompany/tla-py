from typing import Literal
import inflection

text = ""
first = ""
second = ""

def title(chars: list[Literal["3", "d", "0", "a", "A", " "]]) -> None:
    global text, first, second
    text = "".join(chars)
    first = inflection.titleize(text)
    second = inflection.titleize(first)

def stable() -> bool:
    return first == second

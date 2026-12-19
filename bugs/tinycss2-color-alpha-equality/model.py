from typing import Literal
from tinycss2.color4 import parse_color

equal = True
same_alpha = True

def compare(a: Literal["1", "0.5"], b: Literal["1", "0.5"]) -> None:
    global equal, same_alpha
    first = parse_color("rgb(255 0 0 / " + a)
    second = parse_color("rgb(255 0 0 / " + b)
    equal = first == second
    same_alpha = a == b

def equality_respects_alpha() -> bool:
    return equal == same_alpha

from typing import Literal
from tinycss2.color5 import parse_color

status = "ok"

def parse(value: Literal["light-dark(red blue)", "light-dark(red,,blue)", "light-dark(red, blue)"]) -> None:
    global status
    color = parse_color(value)
    valid = value == "light-dark(red, blue)"
    status = "correct" if (color is not None) == valid else "wrong"

def requires_comma() -> bool:
    return status != "wrong"

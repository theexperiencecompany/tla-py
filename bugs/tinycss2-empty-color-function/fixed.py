from typing import Literal
from tinycss2.color4 import parse_color

status = "ok"

def parse(value: Literal["color()", "color(srgb 1 0 0)"]) -> None:
    global status
    try:
        color = parse_color(value)
        status = "invalid" if color is None else "parsed"
    except Exception:
        status = "crashed"

def does_not_crash() -> bool:
    return status != "crashed"

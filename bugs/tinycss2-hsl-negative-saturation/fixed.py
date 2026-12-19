from typing import Literal
from tinycss2.color4 import parse_color

status = "ok"

def parse(value: Literal["hsl(0 -50% 50%)", "hsl(0 50% 50%)"]) -> None:
    global status
    color = parse_color(value)
    status = "clamped" if color.coordinates[1] >= 0 else "negative"

def saturation_is_clamped() -> bool:
    return status != "negative"

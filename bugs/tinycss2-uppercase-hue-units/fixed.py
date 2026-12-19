from typing import Literal
from tinycss2.color4 import parse_color

status = "ok"

def parse(value: Literal["hsl(180deg 50% 50%)", "hsl(180DEG 50% 50%)"]) -> None:
    global status
    status = "parsed" if parse_color(value) is not None else "rejected"

def accepts_hue_units() -> bool:
    return status != "rejected"

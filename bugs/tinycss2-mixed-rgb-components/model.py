from typing import Literal
from tinycss2.color4 import parse_color

status = "ok"

def parse(value: Literal["rgb(100% 0 0)", "rgb(100% 0% 0%)"]) -> None:
    global status
    status = "parsed" if parse_color(value) is not None else "rejected"

def accepts_mixed_rgb_components() -> bool:
    return status != "rejected"

from typing import Literal
from tinycss2.color4 import parse_color

status = "ok"

def parse(value: Literal["rgb(300 -50 0)", "rgb(255 0 0)"]) -> None:
    global status
    color = parse_color(value)
    in_range = all(0 <= coordinate <= 1 for coordinate in color.coordinates)
    status = "in_range" if in_range else "out_of_range"

def rgb_channels_are_clamped() -> bool:
    return status != "out_of_range"

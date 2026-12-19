from typing import Literal
from tinycss2.color4 import parse_color

status = "ok"

def parse(value: Literal["lab(150 0 0)", "oklab(2 0 0)", "oklch(-1 -0.5 0)", "lab(50 0 0)"]) -> None:
    global status
    color = parse_color(value)
    l = color.coordinates[0]
    if color.space == "lab":
        ok = 0 <= l <= 100
    elif color.space == "oklch":
        ok = 0 <= l <= 1 and color.coordinates[1] >= 0
    else:
        ok = 0 <= l <= 1
    status = "in_range" if ok else "out_of_range"

def lightness_and_chroma_clamped() -> bool:
    return status != "out_of_range"

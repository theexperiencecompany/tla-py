from typing import Literal
from tinycss2.color5 import parse_color

status = "ok"

def parse(value: Literal["device-cmyk(none 0 0 0)", "device-cmyk(0 0 0 0)"]) -> None:
    global status
    try:
        color = parse_color(value)
    except Exception:
        status = "crashed"
        return
    status = "parsed" if color is not None and color.space == "device-cmyk" else "rejected"

def parses_valid_cmyk() -> bool:
    return status != "crashed" and status != "rejected"

from typing import Literal
from tinycss2.color5 import parse_color

status = "ok"

def choose(scheme: Literal["dark", "light"]) -> None:
    global status
    color = parse_color("light-dark(red, blue)", color_schemes=scheme)
    expected = (0.0, 0.0, 1.0) if scheme == "dark" else (1.0, 0.0, 0.0)
    status = "correct" if tuple(color.coordinates) == expected else "wrong"

def honors_string_scheme() -> bool:
    return status != "wrong"

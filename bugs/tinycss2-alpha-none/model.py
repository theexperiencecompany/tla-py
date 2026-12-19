from typing import Literal
from tinycss2.color4 import parse_color

seen = "rgb(1 2 3 / 1)"
ok = True

def parse(value: Literal["rgb(1 2 3 / none)", "rgb(1 2 3 / 1)"]) -> None:
    global seen, ok
    seen = value
    ok = parse_color(value) is not None

def alpha_none_is_valid() -> bool:
    return ok

from typing import Literal
from hyperlink import URL

text = "?a=1&b=2&c=3"

def set_param(query: Literal["?a=1&b=2&c=3", "?b=2&c=3"]) -> None:
    global text
    text = URL.from_text(query).set("a", "1").to_text()

def new_param_is_appended() -> bool:
    return text in ("?a=1&b=2&c=3", "?b=2&c=3&a=1")

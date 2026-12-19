from typing import Literal
import tinycss2

text = ""
once = ""
twice = ""

def serialize(chars: list[Literal["\"", "'", "\n", "a", "\\", "/"]]) -> None:
    global text, once, twice
    text = "".join(chars)
    once = tinycss2.serialize(tinycss2.parse_component_value_list(text))
    twice = tinycss2.serialize(tinycss2.parse_component_value_list(once))

def stable() -> bool:
    return once == twice

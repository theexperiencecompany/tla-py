from typing import Literal
from glom import glom, Flatten

init_kind = ""
result = ""
error = ""

def flatten_with(init: Literal["list", "tuple"]) -> None:
    global init_kind, result, error
    init_kind = init
    try:
        if init == "tuple":
            got = glom([[1], [2]], Flatten(init=tuple))
        else:
            got = glom([[1], [2]], Flatten(init=list))
        result = repr(got)
        error = ""
    except Exception as exc:
        result = ""
        error = f"{type(exc).__name__}: {exc}"

def tuple_init_flattens() -> bool:
    return init_kind != "tuple" or (not error and result == "(1, 2)")

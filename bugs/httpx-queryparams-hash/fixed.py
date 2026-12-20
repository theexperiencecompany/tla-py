from typing import Literal
from httpx import QueryParams

checked = False
same_hash = True

def compare(order: Literal["same", "reversed"]) -> None:
    global checked, same_hash
    checked = True
    first = QueryParams("a=1&b=2")
    if order == "reversed":
        second = QueryParams("b=2&a=1")
    else:
        second = QueryParams("a=1&b=2")
    same_hash = (first == second) and (hash(first) == hash(second))

def equal_params_hash_equal() -> bool:
    return not checked or same_hash

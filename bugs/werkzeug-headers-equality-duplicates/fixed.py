from typing import Literal
from werkzeug.datastructures import Headers

checked = False
equal = False

def compare(other: Literal["duplicate", "different"]) -> None:
    global checked, equal
    checked = True
    first = Headers([("X-Test", "1")])
    if other == "duplicate":
        second = Headers([("X-Test", "1"), ("X-Test", "1")])
    else:
        second = Headers([("X-Test", "1"), ("X-Test", "2")])
    equal = first == second

def different_headers_are_unequal() -> bool:
    return not checked or not equal

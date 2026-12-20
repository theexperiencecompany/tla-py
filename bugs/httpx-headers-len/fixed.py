from typing import Literal
from httpx import Headers

checked = False
count = 0

def measure(duplicates: Literal[False, True]) -> None:
    global checked, count
    checked = True
    if duplicates:
        count = len(Headers([("x-test", "1"), ("x-test", "2")]))
    else:
        count = len(Headers([("x-test", "1")]))

def len_counts_distinct_headers() -> bool:
    return not checked or count == 1

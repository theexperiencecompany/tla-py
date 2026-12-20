from typing import Literal
from box import BoxList

kind = ""
result = ""
error = ""

def convert(choice: Literal["same_order", "reordered"]) -> None:
    global kind, result, error
    kind = choice
    if choice == "same_order":
        rows = [{"a": 1, "b": 2}, {"a": 3, "b": 4}]
    else:
        rows = [{"a": 1, "b": 2}, {"b": 4, "a": 3}]
    try:
        result = BoxList(rows).to_csv()
        error = ""
    except Exception as exc:
        result = ""
        error = f"{type(exc).__name__}: {exc}"

def same_keys_same_csv() -> bool:
    return not kind or (not error and result == "a,b\r\n1,2\r\n3,4\r\n")

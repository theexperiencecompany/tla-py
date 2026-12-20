from typing import Literal
from box import BoxList

kind = ""
result = ""
error = ""

def convert(choice: Literal["empty", "one"]) -> None:
    global kind, result, error
    kind = choice
    try:
        if choice == "empty":
            result = BoxList([]).to_csv()
        else:
            result = BoxList([{"a": 1, "b": 2}]).to_csv()
        error = ""
    except Exception as exc:
        result = ""
        error = f"{type(exc).__name__}: {exc}"

def empty_list_writes_empty_csv() -> bool:
    if not kind:
        return True
    if kind == "empty":
        return not error and result == ""
    return not error and result == "a,b\r\n1,2\r\n"

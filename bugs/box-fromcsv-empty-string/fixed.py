from typing import Literal
from box import BoxList

kind = ""
result = ""
error = ""

def parse(choice: Literal["empty", "whitespace", "one"]) -> None:
    global kind, result, error
    kind = choice
    try:
        if choice == "empty":
            parsed = BoxList.from_csv(csv_string="")
        elif choice == "whitespace":
            parsed = BoxList.from_csv(csv_string=" ")
        else:
            parsed = BoxList.from_csv(csv_string="a,b\n1,2\n")
        result = repr(parsed.to_list())
        error = ""
    except Exception as exc:
        result = ""
        error = f"{type(exc).__name__}: {exc}"

def empty_csv_parses_empty_list() -> bool:
    if kind == "one":
        return not error and result == "[{'a': '1', 'b': '2'}]"
    return not kind or (not error and result == "[]")

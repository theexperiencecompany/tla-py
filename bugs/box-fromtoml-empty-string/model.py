from typing import Literal
from box import Box

kind = ""
result = ""
error = ""

def parse(choice: Literal["empty", "whitespace", "one"]) -> None:
    global kind, result, error
    kind = choice
    try:
        if choice == "empty":
            parsed = Box.from_toml("")
        elif choice == "whitespace":
            parsed = Box.from_toml(" ")
        else:
            parsed = Box.from_toml("a = 1\n")
        result = repr(parsed.to_dict())
        error = ""
    except Exception as exc:
        result = ""
        error = f"{type(exc).__name__}: {exc}"

def empty_toml_parses_empty_box() -> bool:
    if not kind:
        return True
    if kind == "one":
        return not error and result == "{'a': 1}"
    return not error and result == "{}"

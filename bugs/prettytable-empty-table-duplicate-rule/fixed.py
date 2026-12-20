from typing import Literal
from prettytable import PrettyTable

kind = ""
text = ""

def render(rows: Literal["none", "one"]) -> None:
    global kind, text
    kind = rows
    table = PrettyTable(["a", "b"])
    if rows == "one":
        table.add_row(["1", "2"])
    text = table.get_string()

def no_duplicate_rule() -> bool:
    lines = text.splitlines()
    return not kind or all(lines[i] != lines[i + 1] for i in range(len(lines) - 1))

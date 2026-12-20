from typing import Literal
from tabulate import tabulate

kind = ""
output = ""

def render(cell: Literal["plain", "pipe"]) -> None:
    global kind, output
    kind = cell
    value = "a|b" if cell == "pipe" else "ab"
    output = tabulate([[value, "c"]], headers=["H1", "H2"], tablefmt="asciidoc")

def pipes_are_escaped() -> bool:
    if not kind:
        return True
    for line in output.splitlines():
        if line.startswith("|") and not line.startswith("|===="):
            unescaped = sum(
                1
                for index, char in enumerate(line)
                if char == "|" and (index == 0 or line[index - 1] != "\\")
            )
            if unescaped != 2:
                return False
    return True

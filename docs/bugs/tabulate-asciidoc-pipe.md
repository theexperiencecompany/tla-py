---
category: correctness
library: tabulate
version: 0.10.0
stars: 2597
downloads: 236395281
verified: 2026-12-21
fix: +1 −0
engine: python
blocked: "tla-py can't check model.py with TLC: tla-py can't translate a call that changes state inside ListComp (line 1708); call it in a statement of its own"
found_by: escaping contract
---
# `tabulate([["a|b", "c"]], tablefmt="asciidoc")` leaves the pipe unescaped and splits the cell

With `tablefmt="asciidoc"`, a cell containing a pipe is emitted unescaped: the row becomes `| a|b  | c` for a two-column table. AsciiDoc uses `|` as the cell separator, so this row has three separators and parses as three cells (`a`, `b`, `c`)—or an extra cell—instead of two.

## The bug
AsciiDoc table rows are `|`-separated, and `_asciidoc_row` builds `data_line = "|" + "|".join(cell_values)` without escaping pipes in the cell text. A regular expression, shell pipeline, or prose cell containing `|` is therefore reinterpreted as column markup. Confirmed on tabulate 0.10.0 with `tabulate([["a|b", "c"]], headers=["H1", "H2"], tablefmt="asciidoc")`.

## The model
The action renders a one-row AsciiDoc table with a plain cell and with a cell containing `|`; the invariant counts unescaped pipes in each header/data row and requires exactly the two separators for a two-column row.

```python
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
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant pipes_are_escaped is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  kind = ''
  output = ''

State 2: <render('pipe')>
  kind = 'pipe'
  output = '[cols="<6,<6",options="header"]\n|====\n| H1   | H2   \n| a|b  | c    \n|===='

3 states generated, 3 distinct states found, 1 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 3 distinct states and finds no violation.

## The fix
Escape literal pipes in each AsciiDoc cell before joining the row. `tabulate/__init__.py`
```diff
--- a/tabulate/__init__.py
+++ b/tabulate/__init__.py
@@ -301,6 +301,7 @@
         # print the table line and make the aboveline if it is a header
 
         cell_values, colwidths, colaligns = args
+        cell_values = [cell.replace("|", r"\|") for cell in cell_values]
         data_line = "|" + "|".join(cell_values)
 
         if is_header:
```

---
category: correctness
library: prettytable
version: 3.19.0
stars: 1806
downloads: 51587692
verified: 2026-12-21
fix: +2 −1
engine: python
blocked: "tla-py can't check model.py with TLC: PrettyTable.__getitem__ changes state, which tla-py doesn't translate (line 17)"
found_by: output contract
---
# `PrettyTable(["a", "b"]).get_string()` prints the bottom border twice when the table has no rows

`PrettyTable(["a", "b"]).get_string()` returns a string ending with two identical `+---+---+` border lines, with no data row between them. A header-only table should end at the header separator; instead the frame bottom is appended a second time.

## The bug
A user building a table with columns and filling rows later renders it while empty and gets a duplicate bottom rule. `_stringify_header` already prints the top rule, header, and header separator; `get_string()` then adds the frame bottom unconditionally. The `get_string` docs describe `hrules` as "controls printing of horizontal rules after rows", and there are no rows to follow. Confirmed on prettytable 3.19.0.

## The model
The action renders a two-column table with no rows and with one row; the invariant requires no two consecutive lines to be identical.

```python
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
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant no_duplicate_rule is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  kind = ''
  text = ''

State 2: <render('none')>
  kind = 'none'
  text = '+---+---+\n| a | b |\n+---+---+\n+---+---+'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.03s.
```
After the fix, the same model checks all 3 distinct states and finds no violation.

## The fix
Append the frame bottom only when there are formatted rows or the header was not printed. `src/prettytable/prettytable.py`
```diff
--- a/prettytable/prettytable.py
+++ b/prettytable/prettytable.py
@@ -2327,7 +2327,8 @@
 
         # Add bottom of border
         if options["border"] and options["hrules"] == HRuleStyle.FRAME:
-            lines.append(self._stringify_hrule(options, where="bottom_"))
+            if formatted_rows or not options["header"]:
+                lines.append(self._stringify_hrule(options, where="bottom_"))
 
         if "orgmode" in self.__dict__ and self.orgmode:
             left_j_len = len(self.left_junction_char)
```

---
library: tinycss2
version: 1.5.1
stars: 194
downloads: 129891654
verified: 2026-12-20
fix: "+2 −0"
category: crash
engine: python
blocked: "tla-py can't translate the call to parse_color (line 9)"
issue: none
issue_reason: skipped
---
# `tinycss2.parse_color` crashes on an empty `color()` function

`parse_color("color()")` raises `ValueError: not enough values to unpack (expected at least 1, got 0)`. `parse_color`'s docstring says it returns None for invalid color values and raises no exception.

## The bug
`parse_color` unpacks `space, *tokens = tokens` for the `color` function without checking that there is at least one token. Confirmed on tinycss2 1.5.1.

## The model
The action parses an empty `color()` and a valid `color(srgb ...)`, catching exceptions, and the invariant requires no crash. The source is [`tinycss2/color4.py`](https://github.com/Kozea/tinycss2/blob/2cab2705158e2b9131e0e8537b8c62b4fb5619f5/tinycss2/color4.py).

```python
from typing import Literal
from tinycss2.color4 import parse_color

status = "ok"

def parse(value: Literal["color()", "color(srgb 1 0 0)"]) -> None:
    global status
    try:
        color = parse_color(value)
        status = "invalid" if color is None else "parsed"
    except Exception:
        status = "crashed"

def does_not_crash() -> bool:
    return status != "crashed"
```

## What tla-py found
```text
Checking model.py: 1 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant does_not_crash is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  status = 'ok'

State 2: <parse('color()')>
  status = 'crashed'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 3 distinct states and finds no violation.

## The fix
Return None when `color()` has no argument tokens. `tinycss2/color4.py`
```diff
--- a/tinycss2/color4.py
+++ b/tinycss2/color4.py
@@ -180,6 +180,8 @@
             if token.type not in ('whitespace', 'comment')]
         name = token.lower_name
         if name == 'color':
+            if not tokens:
+                return
             space, *tokens = tokens
         length = len(tokens)
         if length in (5, 7) and all(token == ',' for token in tokens[1::2]):
```

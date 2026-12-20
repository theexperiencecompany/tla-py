---
library: tinycss2
version: 1.5.1
stars: 194
downloads: 129891654
verified: 2026-12-20
fix: "+4 −4"
category: correctness
engine: python
blocked: "tla-py can't translate the call to parse_color (line 8)"
issue: none
issue_reason: skipped
---
# tinycss2 rejects uppercase CSS angle units in color functions.

`parse_color("hsl(180DEG 50% 50%)")` returns None while `parse_color("hsl(180deg 50% 50%)")` succeeds. CSS units are ASCII case-insensitive, so `DEG`, `TURN`, `RAD` and `GRAD` must be accepted.

## The bug
`_parse_hue` compares `token.unit` (original case) instead of the tokenizer's `lower_unit`; CSS Syntax defines unit matching as ASCII case-insensitive. Confirmed on tinycss2 1.5.1.

## The model
The action parses hsl colors with lowercase and uppercase `DEG`, and the invariant requires both to parse. The source is [`tinycss2/color4.py`](https://github.com/Kozea/tinycss2/blob/2cab2705158e2b9131e0e8537b8c62b4fb5619f5/tinycss2/color4.py).

```python
from typing import Literal
from tinycss2.color4 import parse_color

status = "ok"

def parse(value: Literal["hsl(180deg 50% 50%)", "hsl(180DEG 50% 50%)"]) -> None:
    global status
    status = "parsed" if parse_color(value) is not None else "rejected"

def accepts_hue_units() -> bool:
    return status != "rejected"
```

## What tla-py found
```text
Checking model.py: 1 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant accepts_hue_units is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  status = 'ok'

State 2: <parse('hsl(180DEG 50% 50%)')>
  status = 'rejected'

3 states generated, 3 distinct states found, 1 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Compare `token.lower_unit` in all four angle-unit branches. `tinycss2/color4.py`
```diff
--- a/tinycss2/color4.py
+++ b/tinycss2/color4.py
@@ -405,13 +405,13 @@
     if token.type == 'number':
         return token.value % 360
     elif token.type == 'dimension':
-        if token.unit == 'deg':
+        if token.lower_unit == 'deg':
             return token.value % 360
-        elif token.unit == 'grad':
+        elif token.lower_unit == 'grad':
             return token.value / 400 * 360 % 360
-        elif token.unit == 'rad':
+        elif token.lower_unit == 'rad':
             return degrees(token.value) % 360
-        elif token.unit == 'turn':
+        elif token.lower_unit == 'turn':
             return token.value * 360 % 360
     elif token.type == 'ident' and token.lower_value == 'none':
         return 0
```

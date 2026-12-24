---
library: tinycss2
version: 1.5.1
stars: 194
downloads: 129891654
verified: 2026-12-20
fix: "+4 −3"
category: correctness
engine: python
blocked: "tla-py can't translate the call to parse_color (line 8)"
issue: none
issue_reason: skipped
---
# tinycss2 rejects modern `rgb()` colors that mix percentages and numbers

`parse_color("rgb(100% 0 0)")` returns None, although CSS Color 4 modern syntax allows percentages and numbers to be freely mixed. Only the legacy comma syntax requires all components to use one type.

## The bug
`_parse_rgb` only accepts all-number or all-percentage token sets. Section 4.1.1 of CSS Color 4 says components using `<percentage>` and `<number>` may be freely mixed in modern syntax, while legacy syntax cannot mix them. Confirmed on tinycss2 1.5.1.

## The model
The action parses mixed-type and all-percentage `rgb()` values, and the invariant requires both to parse. The source is [`tinycss2/color4.py`](https://github.com/Kozea/tinycss2/blob/2cab2705158e2b9131e0e8537b8c62b4fb5619f5/tinycss2/color4.py).

```python
from typing import Literal
from tinycss2.color4 import parse_color

status = "ok"

def parse(value: Literal["rgb(100% 0 0)", "rgb(100% 0% 0%)"]) -> None:
    global status
    status = "parsed" if parse_color(value) is not None else "rejected"

def accepts_mixed_rgb_components() -> bool:
    return status != "rejected"
```

## What tla-py found
```text
Checking model.py: 1 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant accepts_mixed_rgb_components is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  status = 'ok'

State 2: <parse('rgb(100% 0 0)')>
  status = 'rejected'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Pass `old_syntax` into `_parse_rgb` and allow mixed types only in modern syntax. `tinycss2/color4.py`
```diff
--- a/tinycss2/color4.py
+++ b/tinycss2/color4.py
@@ -196,7 +196,7 @@
         if alpha is None:
             return
         if name in ('rgb', 'rgba'):
-            return _parse_rgb(args, alpha)
+            return _parse_rgb(args, alpha, old_syntax)
         elif name in ('hsl', 'hsla'):
             return _parse_hsl(args, alpha)
         elif name == 'hwb':
@@ -229,7 +229,7 @@
             return min(1, max(0, args[0].value / 100))
 
 
-def _parse_rgb(args, alpha):
+def _parse_rgb(args, alpha, old_syntax=False):
     """Parse a list of RGB channels.
 
     If args is a list of 3 NUMBER tokens or 3 PERCENTAGE tokens, return
@@ -238,7 +238,8 @@
     Input R, G, B ranges are [0, 255], output are [0, 1].
 
     """
-    if _types(args) not in (set(), {'number'}, {'percentage'}):
+    types = _types(args)
+    if not types <= {'number', 'percentage'} or (old_syntax and types not in (set(), {'number'}, {'percentage'})):
         return
     coordinates = [
         arg.value / 255 if arg.type == 'number' else
```

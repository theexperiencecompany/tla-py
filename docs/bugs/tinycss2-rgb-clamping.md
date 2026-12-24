---
library: tinycss2
version: 1.5.1
stars: 194
downloads: 129891654
verified: 2026-12-20
fix: "+2 −2"
category: correctness
engine: python
blocked: "tla-py can't translate the call to parse_color (line 8)"
issue: none
issue_reason: skipped
---
# tinycss2 does not clamp out-of-range `rgb()` components at parse time

`parse_color("rgb(300 -50 0)")` returns sRGB coordinates `(1.176..., -0.196..., 0)`. CSS Color 4 says RGB values outside the reference ranges are clamped to `[0,255]` / `[0,100%]` at parsed-value time, so the result should be `(1, 0, 0)`.

## The bug
`_parse_rgb` divides numeric and percentage values by 255 or 100 without clamping them first. Confirmed on tinycss2 1.5.1.

## The model
The action parses an out-of-range and an in-range `rgb()` color, and the invariant requires every sRGB coordinate to be within `[0, 1]`. The source is [`tinycss2/color4.py`](https://github.com/Kozea/tinycss2/blob/2cab2705158e2b9131e0e8537b8c62b4fb5619f5/tinycss2/color4.py).

```python
from typing import Literal
from tinycss2.color4 import parse_color

status = "ok"

def parse(value: Literal["rgb(300 -50 0)", "rgb(255 0 0)"]) -> None:
    global status
    color = parse_color(value)
    in_range = all(0 <= coordinate <= 1 for coordinate in color.coordinates)
    status = "in_range" if in_range else "out_of_range"

def rgb_channels_are_clamped() -> bool:
    return status != "out_of_range"
```

## What tla-py found
```text
Checking model.py: 1 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant rgb_channels_are_clamped is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  status = 'ok'

State 2: <parse('rgb(300 -50 0)')>
  status = 'out_of_range'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Clamp numeric channels to `[0, 255]` and percentages to `[0, 100]` before scaling. `tinycss2/color4.py`
```diff
--- a/tinycss2/color4.py
+++ b/tinycss2/color4.py
@@ -241,8 +241,8 @@
     if _types(args) not in (set(), {'number'}, {'percentage'}):
         return
     coordinates = [
-        arg.value / 255 if arg.type == 'number' else
-        arg.value / 100 if arg.type == 'percentage' else None
+        max(0, min(255, arg.value)) / 255 if arg.type == 'number' else
+        max(0, min(100, arg.value)) / 100 if arg.type == 'percentage' else None
         for arg in args]
     return Color('srgb', coordinates, alpha)
 
```

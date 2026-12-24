---
library: tinycss2
version: 1.5.1
stars: 194
downloads: 129891654
verified: 2026-12-20
fix: "+1 −1"
category: crash
engine: python
blocked: "tla-py can't translate the call to parse_color (line 9)"
issue: none
issue_reason: skipped
---
# tinycss2 crashes on valid `device-cmyk()` colors containing `none`

`parse_color5("device-cmyk(none 0 0 0)")` raises `TypeError: float() argument must be a string or a real number, not 'NoneType'`. CSS Color 5 defines modern `device-cmyk()` components as `<number> | <percentage> | none`, and `parse_color` promises None or a Color, not a crash.

## The bug
`_parse_device_cmyk` accepts `none` via `_types` (which ignores it), maps it to None, and then calls `float(channel)` on every component. Confirmed on tinycss2 1.5.1.

## The model
The action parses `device-cmyk(none 0 0 0)` and a numeric `device-cmyk`, catching exceptions, and the invariant requires both to produce a device-cmyk Color. The source is [`tinycss2/color5.py`](https://github.com/Kozea/tinycss2/blob/2cab2705158e2b9131e0e8537b8c62b4fb5619f5/tinycss2/color5.py).

```python
from typing import Literal
from tinycss2.color5 import parse_color

status = "ok"

def parse(value: Literal["device-cmyk(none 0 0 0)", "device-cmyk(0 0 0 0)"]) -> None:
    global status
    try:
        color = parse_color(value)
    except Exception:
        status = "crashed"
        return
    status = "parsed" if color is not None and color.space == "device-cmyk" else "rejected"

def parses_valid_cmyk() -> bool:
    return status != "crashed" and status != "rejected"
```

## What tla-py found
```text
Checking model.py: 1 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant parses_valid_cmyk is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  status = 'ok'

State 2: <parse('device-cmyk(none 0 0 0)')>
  status = 'crashed'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Preserve None components while clamping only numeric and percentage channels. `tinycss2/color5.py`
```diff
--- a/tinycss2/color5.py
+++ b/tinycss2/color5.py
@@ -101,7 +101,7 @@
         arg.value if arg.type == 'number' else
         arg.value / 100 if arg.type == 'percentage' else None
         for arg in args]
-    cmyk = [max(0., min(1., float(channel))) for channel in cmyk]
+    cmyk = [None if channel is None else max(0., min(1., float(channel))) for channel in cmyk]
     return Color('device-cmyk', cmyk, alpha)
 
 
```

---
library: tinycss2
version: 1.5.1
stars: 194
downloads: 129891654
verified: 2026-12-20
fix: "+1 −1"
category: correctness
engine: python
blocked: "tla-py can't translate the call to parse_color (line 8)"
issue: none
issue_reason: skipped
---
# tinycss2 leaves negative `hsl()` saturation unclamped

`parse_color("hsl(0 -50% 50%)")` returns saturation -50, and converting to sRGB yields `(0.25, 0.75, 0.75)` instead of gray. CSS Color 4 explicitly requires negative saturation to be clamped to 0% at parsed-value time.

## The bug
`_parse_hsl` stores `args[1].value` without applying `max(0, ...)`; the spec's HSL section calls out this historical parse-time clamp. Confirmed on tinycss2 1.5.1.

## The model
The action parses negative and positive saturation values, and the invariant requires parsed saturation never to be negative. The source is [`tinycss2/color4.py`](https://github.com/Kozea/tinycss2/blob/2cab2705158e2b9131e0e8537b8c62b4fb5619f5/tinycss2/color4.py).

```python
from typing import Literal
from tinycss2.color4 import parse_color

status = "ok"

def parse(value: Literal["hsl(0 -50% 50%)", "hsl(0 50% 50%)"]) -> None:
    global status
    color = parse_color(value)
    status = "clamped" if color.coordinates[1] >= 0 else "negative"

def saturation_is_clamped() -> bool:
    return status != "negative"
```

## What tla-py found
```text
Checking model.py: 1 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant saturation_is_clamped is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  status = 'ok'

State 2: <parse('hsl(0 -50% 50%)')>
  status = 'negative'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Clamp HSL saturation to at least zero. `tinycss2/color4.py`
```diff
--- a/tinycss2/color4.py
+++ b/tinycss2/color4.py
@@ -262,7 +262,7 @@ def _parse_hsl(args, alpha):
         return
     coordinates = [
         None if args[0].type == 'ident' else hue,
-        None if args[1].type == 'ident' else args[1].value,
+        None if args[1].type == 'ident' else max(0, args[1].value),
         None if args[2].type == 'ident' else args[2].value,
     ]
     return Color('hsl', coordinates, alpha)
```

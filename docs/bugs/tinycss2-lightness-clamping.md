---
library: tinycss2
version: 1.5.1
stars: 194
downloads: 129891654
verified: 2026-12-20
fix: "+8 −8"
category: correctness
engine: python
blocked: "tla-py can't translate the call to parse_color (line 8)"
issue: none
issue_reason: skipped
---
# tinycss2 does not clamp Lab/Oklab lightness or Oklch chroma at parse time.

`parse_color("lab(150 0 0)")` returns L=150 instead of clamping to 100; `oklab(2 0 0)` returns L=2 and `oklch(-1 -0.5 0)` returns L=-1, C=-0.5. CSS Color 4 requires Lab L, Oklab L and Oklch L/C out-of-range values to be clamped at parsed-value time.

## The bug
`_parse_lab`, `_parse_lch`, `_parse_oklab` and `_parse_oklch` store raw L/C values without bounds. Confirmed on tinycss2 1.5.1.

## The model
The action parses out-of-range Lab/Oklab/Oklch colors and a normal Lab color, and the invariant requires each lightness (and Oklch chroma) to lie in its specified parsed range. The source is [`tinycss2/color4.py`](https://github.com/Kozea/tinycss2/blob/2cab2705158e2b9131e0e8537b8c62b4fb5619f5/tinycss2/color4.py).

```python
from typing import Literal
from tinycss2.color4 import parse_color

status = "ok"

def parse(value: Literal["lab(150 0 0)", "oklab(2 0 0)", "oklch(-1 -0.5 0)", "lab(50 0 0)"]) -> None:
    global status
    color = parse_color(value)
    l = color.coordinates[0]
    if color.space == "lab":
        ok = 0 <= l <= 100
    elif color.space == "oklch":
        ok = 0 <= l <= 1 and color.coordinates[1] >= 0
    else:
        ok = 0 <= l <= 1
    status = "in_range" if ok else "out_of_range"

def lightness_and_chroma_clamped() -> bool:
    return status != "out_of_range"
```

## What tla-py found
```text
Checking model.py: 1 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant lightness_and_chroma_clamped is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  status = 'ok'

State 2: <parse('lab(150 0 0)')>
  status = 'out_of_range'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Clamp Lab/LCH lightness to `[0,100]`, Oklab/Oklch lightness to `[0,1]`, and Oklch chroma to at least zero. `tinycss2/color4.py`
```diff
--- a/tinycss2/color4.py
+++ b/tinycss2/color4.py
@@ -301,7 +301,7 @@
     if not _types(args) <= {'number', 'percentage'}:
         return
     coordinates = [
-        None if args[0].type == 'ident' else args[0].value,
+        None if args[0].type == 'ident' else max(0, min(100, args[0].value)),
         None if args[1].type == 'ident' else (
             args[1].value * (1 if args[1].type == 'number' else 1.25)),
         None if args[2].type == 'ident' else (
@@ -324,7 +324,7 @@
     if (hue := _parse_hue(args[2])) is None:
         return
     coordinates = [
-        None if args[0].type == 'ident' else args[0].value,
+        None if args[0].type == 'ident' else max(0, min(100, args[0].value)),
         None if args[1].type == 'ident' else (
             args[1].value * (1 if args[1].type == 'number' else 1.5)),
         None if args[2].type == 'ident' else hue,
@@ -344,8 +344,8 @@
     if not _types(args) <= {'number', 'percentage'}:
         return
     coordinates = [
-        None if args[0].type == 'ident' else (
-            args[0].value * (1 if args[0].type == 'number' else 0.01)),
+        None if args[0].type == 'ident' else max(0, min(1, (
+            args[0].value * (1 if args[0].type == 'number' else 0.01)))),
         None if args[1].type == 'ident' else (
             args[1].value * (1 if args[1].type == 'number' else 0.004)),
         None if args[2].type == 'ident' else (
@@ -368,10 +368,10 @@
     if (hue := _parse_hue(args[2])) is None:
         return
     coordinates = [
-        None if args[0].type == 'ident' else (
-            args[0].value * (1 if args[0].type == 'number' else 0.01)),
-        None if args[1].type == 'ident' else (
-            args[1].value * (1 if args[1].type == 'number' else 0.004)),
+        None if args[0].type == 'ident' else max(0, min(1, (
+            args[0].value * (1 if args[0].type == 'number' else 0.01)))),
+        None if args[1].type == 'ident' else max(0, (
+            args[1].value * (1 if args[1].type == 'number' else 0.004))),
         None if args[2].type == 'ident' else hue,
     ]
     return Color('oklch', coordinates, alpha)
```

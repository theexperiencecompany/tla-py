---
library: tinycss2
version: 1.5.1
stars: 194
downloads: 129891654
verified: 2026-12-20
fix: "+17 −3"
category: correctness
engine: python
blocked: "tla-py can't translate a value of type float to TLA+"
issue: none
issue_reason: skipped
---
# tinycss2 converts `xyz-d65` and Oklab colors to Lab without D65-to-D50 chromatic adaptation

Converting sRGB blue's D65 XYZ value to Lab with `Color.to("lab")` returns L=32.3009, a=79.1953, b=-107.8555 instead of the CSS Color 4 value `lab(29.567% 68.298 -112.0294)`. Lab and LCH are D50-based, so D65 XYZ must be adapted to D50 first.

## The bug
`Color.to("lab")` calls `_xyz_to_lab(..., D65)` for `xyz-d65`, `oklab` and `oklch`, while only `xyz-d50` uses D50; CSS Color 4 requires linear Bradford adaptation from D65 to D50 for non-D50 white points. Confirmed on tinycss2 1.5.1.

## The model
The action converts the D65 XYZ coordinates of sRGB blue to Lab, and the invariant matches the CSS Color 4 Lab values within rounding tolerance. The source is [`tinycss2/color4.py`](https://github.com/Kozea/tinycss2/blob/2cab2705158e2b9131e0e8537b8c62b4fb5619f5/tinycss2/color4.py).

```python
from typing import Literal
from tinycss2.color4 import parse_color

measured_l = 29.567
measured_a = 68.298
measured_b = -112.0294

def convert(_: Literal[True]) -> None:
    global measured_l, measured_a, measured_b
    color = parse_color("color(xyz-d65 0.1804807884018343 0.07219231536073371 0.9505321522496607)")
    lab = color.to("lab")
    measured_l, measured_a, measured_b = lab.coordinates

def matches_css_blue_lab() -> bool:
    return (
        abs(measured_l - 29.567) < 0.01
        and abs(measured_a - 68.298) < 0.02
        and abs(measured_b + 112.0294) < 0.02
    )
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant matches_css_blue_lab is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  measured_l = 29.567
  measured_a = 68.298
  measured_b = -112.0294

State 2: <convert(True)>
  measured_l = 32.30087290398018
  measured_a = 79.19527030740426
  measured_b = -107.85546553974265

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Add the linear Bradford D65-to-D50 matrix and adapt XYZ before converting to D50-based Lab. `tinycss2/color4.py`
```diff
--- a/tinycss2/color4.py
+++ b/tinycss2/color4.py
@@ -120,7 +120,7 @@
                 lab = _xyz_to_lab(*coordinates, D50)
                 return Color(space, lab, self.alpha)
             elif self.space == 'xyz-d65':
-                lab = _xyz_to_lab(*coordinates, D65)
+                lab = _xyz_to_lab(*_d65_to_d50(coordinates), D50)
                 return Color(space, lab, self.alpha)
             elif self.space == 'lch':
                 a = coordinates[1] * cos(radians(coordinates[2]))
@@ -128,13 +128,13 @@
                 return Color(space, (coordinates[0], a, b), self.alpha)
             elif self.space == 'oklab':
                 xyz = _oklab_to_xyz(*coordinates)
-                lab = _xyz_to_lab(*xyz, D65)
+                lab = _xyz_to_lab(*_d65_to_d50(xyz), D50)
                 return Color(space, lab, self.alpha)
             elif self.space == 'oklch':
                 a = coordinates[1] * cos(radians(coordinates[2]))
                 b = coordinates[1] * sin(radians(coordinates[2]))
                 xyz = _oklab_to_xyz(coordinates[0], a, b)
-                lab = _xyz_to_lab(*xyz, D65)
+                lab = _xyz_to_lab(*_d65_to_d50(xyz), D50)
                 return Color(space, lab, self.alpha)
         raise NotImplementedError
 
@@ -467,6 +467,20 @@
     return X, Y, Z
 
 
+_D65_TO_D50 = (
+    (1.0479297925449969, 0.022946870601609652, -0.05019226628920524),
+    (0.02962780877005599, 0.9904344267538799, -0.017073799063418826),
+    (-0.009243040646204504, 0.015055191490298152, 0.7518742814281371),
+)
+
+
+def _d65_to_d50(xyz):
+    return tuple(
+        sum(_D65_TO_D50[i][j] * xyz[j] for j in range(3))
+        for i in range(3)
+    )
+
+
 def _oklab_to_xyz(L, a, b):
     lab = (L, a, b)
     lms = [sum(_OKLAB_TO_LMS[i][j] * lab[j] for j in range(3)) for i in range(3)]
```

---
library: tinycss2
version: 1.5.1
stars: 194
downloads: 129891654
verified: 2026-12-20
fix: "+9 −4"
category: correctness
engine: python
blocked: "tla-py can't translate the call to parse_color (line 10)"
issue: none
issue_reason: skipped
---
# tinycss2 rejects the valid CSS Color 4 `none` keyword for alpha

`parse_color("rgb(1 2 3 / none)")` returns None. CSS Color 4 grammar for modern `rgb()` is `[ / [<alpha-value> | none] ]?`, and section 4.4 says `none` is allowed for any component in modern color functions.

## The bug
`_parse_alpha` returns None for both invalid alpha and `none`, and `parse_color` treats None as invalid; `Color.__init__` also unconditionally converts alpha with `float()`, so the color model cannot represent a missing alpha. Confirmed on tinycss2 1.5.1.

## The model
The action parses `rgb(1 2 3 / none)` and `rgb(1 2 3 / 1)`, and the invariant requires both to produce a Color object. The source is [`tinycss2/color4.py`](https://github.com/Kozea/tinycss2/blob/2cab2705158e2b9131e0e8537b8c62b4fb5619f5/tinycss2/color4.py).

```python
from typing import Literal
from tinycss2.color4 import parse_color

seen = "rgb(1 2 3 / 1)"
ok = True

def parse(value: Literal["rgb(1 2 3 / none)", "rgb(1 2 3 / 1)"]) -> None:
    global seen, ok
    seen = value
    ok = parse_color(value) is not None

def alpha_none_is_valid() -> bool:
    return ok
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant alpha_none_is_valid is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  seen = 'rgb(1 2 3 / 1)'
  ok = True

State 2: <parse('rgb(1 2 3 / none)')>
  seen = 'rgb(1 2 3 / none)'
  ok = False

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Allow `Color.alpha` to be None and recognize `none` as a valid alpha token. `tinycss2/color4.py`
```diff
--- a/tinycss2/color4.py
+++ b/tinycss2/color4.py
@@ -35,7 +35,7 @@
         self.coordinates = tuple(
             None if coordinate is None else float(coordinate)
             for coordinate in coordinates)
-        self.alpha = max(0., min(1., float(alpha)))
+        self.alpha = None if alpha is None else max(0., min(1., float(alpha)))
 
     def __repr__(self):
         coordinates = ' '.join(str(coordinate) for coordinate in self.coordinates)
@@ -192,9 +192,14 @@
             old_syntax = False
         else:
             return
-        args, alpha = tokens[:3], _parse_alpha(tokens[3:])
-        if alpha is None:
-            return
+        args = tokens[:3]
+        alpha_tokens = tokens[3:]
+        if len(alpha_tokens) == 1 and alpha_tokens[0].type == 'ident' and alpha_tokens[0].lower_value == 'none':
+            alpha = None
+        else:
+            alpha = _parse_alpha(alpha_tokens)
+            if alpha is None:
+                return
         if name in ('rgb', 'rgba'):
             return _parse_rgb(args, alpha)
         elif name in ('hsl', 'hsla'):
```

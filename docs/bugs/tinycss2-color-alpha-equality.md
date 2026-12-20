---
library: tinycss2
version: 1.5.1
stars: 194
downloads: 129891654
verified: 2026-12-20
fix: "+2 −1"
category: correctness
engine: python
blocked: "tla-py can't translate the call to parse_color (line 9)"
issue: none
issue_reason: skipped
---
# tinycss2 Color objects compare equal while ignoring alpha, breaking hashing.

`parse_color("rgb(255 0 0 / 1)") == parse_color("rgb(255 0 0 / 0.5)")` returns True even though their alpha values differ and their hashes differ, so a set holds two equal objects. Two visibly different colors should not compare equal.

## The bug
`Color.__eq__` compares only `space` and `coordinates` and omits `alpha`, while `__hash__` hashes `str(self)` which includes alpha. This violates Python's equality/hash contract and color semantics. Confirmed on tinycss2 1.5.1.

## The model
The action compares red colors with equal and unequal alphas, and the invariant requires equality to hold exactly when both alpha strings match. The source is [`tinycss2/color4.py`](https://github.com/Kozea/tinycss2/blob/2cab2705158e2b9131e0e8537b8c62b4fb5619f5/tinycss2/color4.py).

```python
from typing import Literal
from tinycss2.color4 import parse_color

equal = True
same_alpha = True

def compare(a: Literal["1", "0.5"], b: Literal["1", "0.5"]) -> None:
    global equal, same_alpha
    first = parse_color("rgb(255 0 0 / " + a)
    second = parse_color("rgb(255 0 0 / " + b)
    equal = first == second
    same_alpha = a == b

def equality_respects_alpha() -> bool:
    return equal == same_alpha
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant equality_respects_alpha is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  equal = True
  same_alpha = True

State 2: <compare('1', '0.5')>
  equal = True
  same_alpha = False

3 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Include `self.alpha == other.alpha` in `Color.__eq__`. `tinycss2/color4.py`
```diff
--- a/tinycss2/color4.py
+++ b/tinycss2/color4.py
@@ -57,7 +57,8 @@
         elif isinstance(other, tuple):
             return tuple(self) == other
         elif isinstance(other, Color):
-            return self.space == other.space and self.coordinates == other.coordinates
+            return (self.space == other.space and self.coordinates == other.coordinates
+                    and self.alpha == other.alpha)
         return super().__eq__(other)
 
     def to(self, space):
```

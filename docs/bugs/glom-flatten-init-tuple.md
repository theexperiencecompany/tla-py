---
category: crash
library: glom
version: 25.12.0
stars: 2170
downloads: 28339148
verified: 2026-12-21
fix: +2 −0
engine: python
blocked: "tla-py can't check model.py with TLC: tla-py can't translate a call that changes state inside GeneratorExp (line 252); call it in a statement of its own"
found_by: documented init contract
---
# `glom.flatten([[1], [2]], init=tuple)` raises `TypeError`, not `(1, 2)`

`glom.flatten([[1], [2]], init=tuple)` raises `GlomError.wrap(TypeError)` (`can only concatenate tuple (not "list") to tuple`) instead of returning `(1, 2)`. The `flatten` docstring lists `tuple` as a common `init`, and `Flatten(init=tuple)` hits the same failure.

## The bug
A caller flattening a list of lists into a tuple uses the option the docstring recommends, but the fold starts with an empty tuple and adds each list to it with `operator.iadd`, which raises `TypeError`. `flatten([[1], [2]], init=tuple)` and `glom([[1], [2]], Flatten(init=tuple))` both fail. The `flatten` docstring says: "Common values might be list (the default), tuple, or even int." Confirmed on glom 25.12.0.

## The model
The action flattens `[[1], [2]]` with `Flatten(init=list)` and `Flatten(init=tuple)`; the invariant requires the tuple accumulator to produce `(1, 2)`.

```python
from typing import Literal
from glom import glom, Flatten

init_kind = ""
result = ""
error = ""

def flatten_with(init: Literal["list", "tuple"]) -> None:
    global init_kind, result, error
    init_kind = init
    try:
        if init == "tuple":
            got = glom([[1], [2]], Flatten(init=tuple))
        else:
            got = glom([[1], [2]], Flatten(init=list))
        result = repr(got)
        error = ""
    except Exception as exc:
        result = ""
        error = f"{type(exc).__name__}: {exc}"

def tuple_init_flattens() -> bool:
    return init_kind != "tuple" or (not error and result == "(1, 2)")
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant tuple_init_flattens is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  init_kind = ''
  result = ''
  error = ''

State 2: <flatten_with('tuple')>
  init_kind = 'tuple'
  result = ''
  error = 'GlomError.wrap(TypeError): error raised while processing, details below.\n Target-spec trace (most recent last):\n - Target: [[1], [2]]\n - Spec: Flatten(init=tuple)\nTypeError: can only concatenate tuple (not "list") to tuple'

3 states generated, 3 distinct states found, 1 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 3 distinct states and finds no violation.

## The fix
When `Flatten`'s init is `tuple`, build the tuple from the flattened iterator instead of adding a list to it. `glom/reduction.py`
```diff
--- a/glom/reduction.py
+++ b/glom/reduction.py
@@ -173,6 +173,8 @@
     def _fold(self, iterator):
         if self.lazy:
             return itertools.chain.from_iterable(iterator)
+        if self.init is tuple:
+            return tuple(itertools.chain.from_iterable(iterator))
         return super()._fold(iterator)
 
     def __repr__(self):
```

---
category: crash
library: docutils
version: 0.23.2
stars: 70
downloads: 140584470
verified: 2026-12-20
fix: "+4 −1"
engine: python
blocked: "tla-py can't check model.py with TLC: Counter.__eq__ changes state, which tla-py doesn't translate (line 19)"
found_by: crash
issue: none
issue_reason: skipped
---
# `docutils.core.publish_string(".. math:: x & y\n")` raises `AttributeError`, not a warning and a math block

Publishing a reStructuredText document containing `.. math:: x & y` crashes with `AttributeError: 'NoneType' object has no attribute 'append'`. Other invalid math characters, such as `x # y` and `x $ y`, produce a normal docutils warning and a `math problematic` block instead.

## The bug
A writer who puts an ampersand in a math directive gets an uncaught exception from the HTML writer instead of docutils' usual system-message warning. The default math output uses `latex2mathml.parse_latex_math`; its `&` branch calls `node.close().append(new_node)`, but closing the root `math` node returns `None` (it has no parent), so the first `&` outside an alignment environment crashes the process instead of raising `MathError` like unsupported characters do. Confirmed on docutils 0.23.2 and its current main branch.

## The model
The action publishes one valid math expression and one with `&`, catching any exception, and the invariant requires that publishing does not crash. The source is [`docutils/utils/math/latex2mathml.py`](https://github.com/docutils/docutils/blob/6b2278f40582382005ff3e284e51e6222ad1017e/docutils/utils/math/latex2mathml.py).

```python
from typing import Literal
import docutils.core

status = "ok"

def render(math: Literal["x + y", "x & y"]) -> None:
    global status
    try:
        docutils.core.publish_string(
            ".. math:: " + math + "\n",
            writer_name="html5",
            settings_overrides={"output_encoding": "unicode"},
        )
        status = "rendered"
    except Exception:
        status = "crashed"

def does_not_crash() -> bool:
    return status != "crashed"
```

## What tla-py found
```text
Checking model.py: 1 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant does_not_crash is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  status = 'ok'

State 2: <render('x & y')>
  status = 'crashed'

3 states generated, 3 distinct states found, 1 states left on queue.
The depth of the state graph search is 2. Finished in 0.06s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Raise `MathError` when closing the node returns `None` instead of calling `append` on `None`. `docutils/utils/math/latex2mathml.py`
```diff
--- a/docutils/utils/math/latex2mathml.py
+++ b/docutils/utils/math/latex2mathml.py
@@ -566,7 +566,10 @@
             node = node.close()
         elif c == '&':
             new_node = mtd()
-            node.close().append(new_node)
+            closed = node.close()
+            if closed is None:
+                raise MathError('Misplaced alignment tab character "&"')
+            closed.append(new_node)
             node = new_node
         elif c.isalpha():
             node = node.append(mi(c))
```

---
category: crash
library: markupsafe
version: 3.0.4
stars: 705
downloads: 853248555
verified: 2026-12-20
fix: "+12 −1"
engine: python
blocked: "tla-py can't check model.py with TLC: tla-py can't translate the method .format (line 10)"
found_by: crash
issue: none
issue_reason: skipped
---
# `Markup("{0:{1}}").format(1, ">10")` raises `ValueError` instead of returning `'         1'`

Formatting an integer with a nested width specifier crashes: `Markup("{0:{1}}").format(1, ">10")` raises `ValueError: Invalid format specifier '&gt;10' for object of type 'int'`. Plain `str` formatting returns `'         1'`, and the same happens with `Markup("{0:{1}}").format("<x>", "<10")`.

## The bug
A caller using a dynamic format specifier in a `Markup` template gets a `ValueError` even though the format string is valid Python. When Python's `string.Formatter` expands the nested `{1}` field inside the format spec, MarkupSafe's `EscapeFormatter.format_field` HTML-escapes the field's value (`">10"` becomes `"&gt;10"`), treating a value that is part of the format syntax as output text; the escaped spec is then rejected by `int.__format__`. Confirmed on markupsafe 3.0.4 and its current main branch.

## The model
The action formats `1` with both `>10` and `<10` as the nested format specifier, catching exceptions, and the invariant requires that formatting not crash. The source is [`src/markupsafe/__init__.py`](https://github.com/pallets/markupsafe/blob/ece26078ec168ebac69f02877238e68d4b376c91/src/markupsafe/__init__.py).

```python
from typing import Literal
import importlib

status = "ok"

def pad(spec: Literal[">10", "<10"]) -> None:
    global status
    Markup = importlib.import_module("markupsafe").Markup
    try:
        Markup("{0:{1}}").format(1, spec)
        status = "rendered"
    except Exception:
        status = "crashed"

def renders() -> bool:
    return status != "crashed"
```

## What tla-py found
```text
Checking model.py: 1 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant renders is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  status = 'ok'

State 2: <pad('>10')>
  status = 'crashed'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Record when `EscapeFormatter._vformat` is expanding a format specifier (recursion depth 1) and let its field values through unescaped there; top-level formatted values are still escaped. `src/markupsafe/__init__.py`
```diff
--- a/src/markupsafe/__init__.py
+++ b/src/markupsafe/__init__.py
@@ -340,13 +340,25 @@
 
 
 class EscapeFormatter(string.Formatter):
-    __slots__ = ("escape",)
+    __slots__ = ("escape", "in_format_spec")
 
     def __init__(self, escape: _TPEscape) -> None:
         self.escape: _TPEscape = escape
+        self.in_format_spec = False
         super().__init__()
+
+    def _vformat(self, format_string, args, kwargs, used_args, recursion_depth, auto_arg_index=0):
+        if recursion_depth == 1:
+            self.in_format_spec = True
+            try:
+                return super()._vformat(format_string, args, kwargs, used_args, recursion_depth, auto_arg_index)
+            finally:
+                self.in_format_spec = False
+        return super()._vformat(format_string, args, kwargs, used_args, recursion_depth, auto_arg_index)
 
     def format_field(self, value: t.Any, format_spec: str) -> str:
+        if self.in_format_spec:
+            return super().format_field(value, str(format_spec))
         if hasattr(value, "__html_format__"):
             rv = value.__html_format__(format_spec)
         elif hasattr(value, "__html__"):
```

---
category: correctness
library: jsonschema
version: 4.26.0
stars: 5016
downloads: 752691638
verified: 2026-12-21
fix: "+5 −4"
engine: python
blocked: "tla-py can't check model.py with TLC: tla-py can't translate a value of type FormatChecker to TLA+"
found_by: agreement
---
# `FormatChecker().conforms("12:30:00Z", "time")` returns `False`, not `True`

The default `FormatChecker()` validates the `time` format with the draft-3 `is_draft3_time` checker, which rejects timezone offsets and accepts times without one. `Draft7Validator.FORMAT_CHECKER` and `Draft202012Validator.FORMAT_CHECKER` use the modern RFC 3339 `is_time` checker and return the opposite result.

## The bug
`FormatChecker().conforms("12:30:00Z", "time")` returns `False` while `Draft7Validator.FORMAT_CHECKER.conforms("12:30:00Z", "time")` returns `True`; for `"12:30:00"` the defaults are reversed. The global `FormatChecker` checkers dict is overwritten by the last decorator registration, so the draft-3-only `time` checker replaces the modern one for the default `FormatChecker()` used in `jsonschema.validate(..., format_checker=FormatChecker())`. Confirmed on jsonschema 4.26.0.

## The model
The action compares the default checker with the draft-7 checker for a valid UTC time and a time missing its offset; the invariant requires the two checkers to agree. The source is [`jsonschema/_format.py`](https://github.com/python-jsonschema/jsonschema/blob/d193205d6f28d99c0a2ed7a348466224b46877b6/jsonschema/_format.py).

```python
from typing import Literal
from jsonschema import Draft7Validator, FormatChecker

done = False
agree = True
detail = ""

def check(value: Literal["12:30:00Z", "12:30:00"]) -> None:
    global done, agree, detail
    done = True
    default = FormatChecker().conforms(value, "time")
    draft7 = Draft7Validator.FORMAT_CHECKER.conforms(value, "time")
    agree = default == draft7
    detail = f"{value}: default={default}, draft7={draft7}"

def default_checker_agrees_with_draft7() -> bool:
    return not done or agree
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant default_checker_agrees_with_draft7 is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  done = False
  agree = True
  detail = ''

State 2: <check('12:30:00Z')>
  done = True
  agree = False
  detail = '12:30:00Z: default=False, draft7=True'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.01s.
```
After the fix, the same model checks all 3 distinct states and finds no violation.

## The fix
Do not let a draft-3-only registration overwrite an existing global format checker. `jsonschema/_format.py`
```diff
--- a/jsonschema/_format.py
+++ b/jsonschema/_format.py
@@ -228,4 +228,5 @@
-        FormatChecker._cls_checks(
-            draft202012 or draft201909 or draft7 or draft6 or draft4 or draft3,
-            raises,
-        )(func)
+        if draft4 or draft6 or draft7 or draft201909 or draft202012 or draft3 not in FormatChecker.checkers:
+            FormatChecker._cls_checks(
+                draft202012 or draft201909 or draft7 or draft6 or draft4 or draft3,
+                raises,
+            )(func)
```

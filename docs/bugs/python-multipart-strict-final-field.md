---
library: python-multipart
version: 0.0.37
stars: 542
downloads: 574680360
fix: "+5 −0"
engine: python
blocked: "tla-py can't translate a value of type bytes to TLA+"
---
# python-multipart's strict querystring parser accepts a final field with no equals sign.

`QuerystringParser(strict_parsing=True)` accepts `b"a=1&b"` and `b"b"` without raising, although its docstring says a field with no equals sign is an error when `strict_parsing` is True. It raises for `b"a=1&b&c=2"`, where the same field is followed by a separator.

## The bug
`_internal_write` only checks for a missing `=` when it finds a following `&`; `finalize` emits the trailing field without checking `FIELD_NAME`. Confirmed on python-multipart 0.0.37.

## The model
The action feeds three bodies to a strict parser and records acceptance/rejection; the invariant requires the two malformed bodies to be rejected and the well-formed one accepted. The source is [`python_multipart/multipart.py`](https://github.com/Kludex/python-multipart/blob/ccae070e8b9cf2aeaa19c2c5f7b8ff1c8ffe3d66/python_multipart/multipart.py).

```python
from typing import Literal
from multipart.multipart import QuerystringParser

body = b"a=1&b=2"
status = "accepted"

def parse(value: Literal[b"a=1&b", b"a=1&b&c=2", b"a=1&b=2"]) -> None:
    global body, status
    body = value
    parser = QuerystringParser(strict_parsing=True)
    try:
        parser.write(value)
        parser.finalize()
        status = "accepted"
    except Exception:
        status = "rejected"

def strict_parsing_rules_hold() -> bool:
    return status == ("accepted" if body == b"a=1&b=2" else "rejected")
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant strict_parsing_rules_hold is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  body = b'a=1&b=2'
  status = 'accepted'

State 2: <parse(b'a=1&b')>
  body = b'a=1&b'
  status = 'accepted'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 3 distinct states and finds no violation.

## The fix
Raise `QuerystringParseError` in `finalize` when strict parsing is on and the parser is still in `FIELD_NAME` state. `python_multipart/multipart.py`
```diff
--- a/python_multipart/multipart.py
+++ b/python_multipart/multipart.py
@@ -1031,6 +1031,11 @@ class QuerystringParser(BaseParser):
         then the on_end callback.
         """
         callbacks = cast("QuerystringCallbacks", self.callbacks)
+        if self.strict_parsing and self.state == FIELD_NAME:
+            raise QuerystringParseError(
+                "When strict_parsing is True, we require an equals sign in all field chunks.",
+                offset=0,
+            )
         # If we're currently in the middle of a field, we finish it.
         if self.state in (FIELD_DATA, FIELD_NAME):
```

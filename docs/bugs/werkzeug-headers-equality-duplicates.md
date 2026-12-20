---
category: correctness
library: werkzeug
version: 3.1.9
stars: 6892
downloads: 229673619
verified: 2026-12-20
fix: "+1 −1"
engine: python
blocked: "in __tlapy_werkzeug_datastructures_headers_Headers__extend: MultiDict subclasses dict, which tla-py doesn't translate"
found_by: equality contract
issue: none
issue_reason: skipped
---
# werkzeug Headers equality ignores duplicate header occurrences.

`Headers([("X-Test", "1")]) == Headers([("X-Test", "1"), ("X-Test", "1")])` returns `True` even though one header has two occurrences of `X-Test` and the other has one. The number of header fields is part of a header collection's value.

## The bug
`Headers.__eq__` converts both lists to `set`, collapsing repeated identical `(name, value)` entries before comparing. Two collections with different raw header lists therefore compare equal. Confirmed on werkzeug 3.1.9.

## The model
The action compares a one-line `Headers` with one containing a duplicate line and with one containing a different value; the invariant requires unequal headers to compare unequal. The source is [`src/werkzeug/datastructures/headers.py`](https://github.com/pallets/werkzeug/blob/0f43c6ebd426039e4b99ec22535c2c8a2ec2f69f/src/werkzeug/datastructures/headers.py).

```python
from typing import Literal
from werkzeug.datastructures import Headers

checked = False
equal = False

def compare(other: Literal["duplicate", "different"]) -> None:
    global checked, equal
    checked = True
    first = Headers([("X-Test", "1")])
    if other == "duplicate":
        second = Headers([("X-Test", "1"), ("X-Test", "1")])
    else:
        second = Headers([("X-Test", "1"), ("X-Test", "2")])
    equal = first == second

def different_headers_are_unequal() -> bool:
    return not checked or not equal
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant different_headers_are_unequal is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  checked = False
  equal = False

State 2: <compare('duplicate')>
  checked = True
  equal = True

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Compare the full sorted header lists instead of sets so multiplicity is preserved. `src/werkzeug/datastructures/headers.py`
```diff
--- a/src/werkzeug/datastructures/headers.py
+++ b/src/werkzeug/datastructures/headers.py
@@ -107,7 +107,7 @@
         def lowered(item: tuple[str, ...]) -> tuple[str, ...]:
             return item[0].lower(), *item[1:]
 
-        return set(map(lowered, other._list)) == set(map(lowered, self._list))
+        return sorted(map(lowered, other._list)) == sorted(map(lowered, self._list))
 
     __hash__ = None  # type: ignore[assignment]
```

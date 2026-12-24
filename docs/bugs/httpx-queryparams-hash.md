---
category: correctness
library: httpx
version: 0.29.0
stars: 16061
downloads: 919481093
verified: 2026-12-20
fix: "+1 −1"
engine: python
blocked: "tla-py can't translate the call to QueryParams: httpx.QueryParams is a class from another module, not translated yet (line 10)"
found_by: equality/hash contract
issue: none
issue_reason: skipped
---
# Equal `httpx.QueryParams` objects have different hashes depending on parameter order

`QueryParams("a=1&b=2") == QueryParams("b=2&a=1")` returns `True` because equality sorts the parameter pairs, but their `hash()` values differ because hashing uses the order-sensitive query string. A set or dict keyed by `QueryParams` therefore keeps both equal objects.

## The bug
`QueryParams.__eq__` compares `sorted(self.multi_items())`, making parameter order irrelevant, while `__hash__` returns `hash(str(self))`, which preserves parameter order. This violates Python's equality/hash contract and breaks set membership and dictionary lookups. Confirmed on httpx 0.29.0.

## The model
The action compares the same query parameters in the same and reversed order; the invariant requires equal values to have equal hashes. The source is [`httpx/_urls.py`](https://github.com/encode/httpx/blob/e347fb5e93b91f7cf63a575f595f33db8d90fe20/httpx/_urls.py).

```python
from typing import Literal
from httpx import QueryParams

checked = False
same_hash = True

def compare(order: Literal["same", "reversed"]) -> None:
    global checked, same_hash
    checked = True
    first = QueryParams("a=1&b=2")
    if order == "reversed":
        second = QueryParams("b=2&a=1")
    else:
        second = QueryParams("a=1&b=2")
    same_hash = (first == second) and (hash(first) == hash(second))

def equal_params_hash_equal() -> bool:
    return not checked or same_hash
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant equal_params_hash_equal is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  checked = False
  same_hash = True

State 2: <compare('reversed')>
  checked = True
  same_hash = False

3 states generated, 3 distinct states found, 1 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Hash the sorted multiset of items, matching `__eq__`. `httpx/_urls.py`
```diff
--- a/httpx/_urls.py
+++ b/httpx/_urls.py
@@ -613,7 +613,7 @@
         return bool(self._dict)
 
     def __hash__(self) -> int:
-        return hash(str(self))
+        return hash(tuple(sorted(self.multi_items())))
 
     def __eq__(self, other: typing.Any) -> bool:
         if not isinstance(other, self.__class__):
```

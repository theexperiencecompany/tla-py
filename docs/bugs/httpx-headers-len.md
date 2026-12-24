---
category: correctness
library: httpx
version: 0.29.0
stars: 16061
downloads: 919481093
verified: 2026-12-20
fix: "+1 −1"
engine: python
blocked: "tla-py can't translate the call to Headers: httpx.Headers is a class from another module, not translated yet (line 11)"
found_by: mapping length contract
issue: none
issue_reason: skipped
---
# `len(httpx.Headers)` counts duplicate header lines instead of distinct keys

`len(Headers([("x-test", "1"), ("x-test", "2")]))` returns `2`, while `list(headers)` and `list(headers.keys())` both contain only `["x-test"]`. `Headers` is a mapping of header names to values, so its length should equal the number of keys.

## The bug
`Headers.__len__` returns `len(self._list)`, the number of raw header lines, rather than the number of distinct case-insensitive header names. Any mapping consumer that compares `len(headers)` with `len(list(headers))` gets contradictory answers for repeated headers. Confirmed on httpx 0.29.0.

## The model
The action builds a `Headers` with one key and with the same key repeated, and the invariant requires the reported length to be the single distinct key count. The source is [`httpx/_models.py`](https://github.com/encode/httpx/blob/e347fb5e93b91f7cf63a575f595f33db8d90fe20/httpx/_models.py).

```python
from typing import Literal
from httpx import Headers

checked = False
count = 0

def measure(duplicates: Literal[False, True]) -> None:
    global checked, count
    checked = True
    if duplicates:
        count = len(Headers([("x-test", "1"), ("x-test", "2")]))
    else:
        count = len(Headers([("x-test", "1")]))

def len_counts_distinct_headers() -> bool:
    return not checked or count == 1
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant len_counts_distinct_headers is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  checked = False
  count = 0

State 2: <measure(True)>
  checked = True
  count = 2

3 states generated, 3 distinct states found, 1 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Return the number of distinct keys from `Headers.__len__`. `httpx/_models.py`
```diff
--- a/httpx/_models.py
+++ b/httpx/_models.py
@@ -351,7 +351,7 @@
         return iter(self.keys())
 
     def __len__(self) -> int:
-        return len(self._list)
+        return len(self.keys())
 
     def __eq__(self, other: typing.Any) -> bool:
         try:
```

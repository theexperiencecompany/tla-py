---
category: correctness
library: hyperlink
version: 21.0.0
stars: 298
downloads: 15707328
verified: 2026-12-20
fix: "+4 −4"
engine: python
blocked: "tla-py can't translate the method .to_text (line 8)"
found_by: query ordering contract
issue: none
issue_reason: skipped
---
# hyperlink `URL.set` inserts a new query parameter before the last existing parameter

`URL.from_text("?b=2&c=3").set("a", "1").to_text()` returns `"?b=2&a=1&c=3"`, putting the new parameter in the middle. `URL.add("a", "1")` appends new parameters at the end, and setting a missing parameter should not reorder unrelated query entries.

## The bug
`URL.set` computes the insertion index with `next(..., -1)`. When the key does not exist, `-1` is used as a Python list slice index and inserts just before the last element instead of at the end. The same expression is duplicated in `DecodedURL.set`. Confirmed on hyperlink 21.0.0.

## The model
The action sets `a=1` on a query that already contains `a` and on one that does not; the invariant requires an existing key to stay in place and a new key to be appended. The source is [`src/hyperlink/_url.py`](https://github.com/python-hyper/hyperlink/blob/978f2e645578aad856fe5e03e2e2c017c8c0f7ca/src/hyperlink/_url.py).

```python
from typing import Literal
from hyperlink import URL

text = "?a=1&b=2&c=3"

def set_param(query: Literal["?a=1&b=2&c=3", "?b=2&c=3"]) -> None:
    global text
    text = URL.from_text(query).set("a", "1").to_text()

def new_param_is_appended() -> bool:
    return text in ("?a=1&b=2&c=3", "?b=2&c=3&a=1")
```

## What tla-py found
```text
Checking model.py: 1 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant new_param_is_appended is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  text = '?a=1&b=2&c=3'

State 2: <set_param('?b=2&c=3')>
  text = '?b=2&a=1&c=3'

3 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Default the insertion index to the end of the filtered list, clamp it, and use `list.insert` in both `URL.set` and `DecodedURL.set`. `src/hyperlink/_url.py`
```diff
--- a/src/hyperlink/_url.py
+++ b/src/hyperlink/_url.py
@@ -1899,9 +1899,9 @@
         # Preserve the original position of the query key in the list
         q = [(k, v) for (k, v) in self.query if k != name]
         idx = next(
-            (i for (i, (k, v)) in enumerate(self.query) if k == name), -1
+            (i for (i, (k, v)) in enumerate(self.query) if k == name), len(q)
         )
-        q[idx:idx] = [(name, value)]
+        q.insert(min(idx, len(q)), (name, value))
         return self.replace(query=q)
 
     def get(self, name):
@@ -2310,8 +2310,8 @@
         "Return a new DecodedURL with query parameter *name* set to *value*"
         query = self.query
         q = [(k, v) for (k, v) in query if k != name]
-        idx = next((i for (i, (k, v)) in enumerate(query) if k == name), -1)
-        q[idx:idx] = [(name, value)]
+        idx = next((i for (i, (k, v)) in enumerate(query) if k == name), len(q))
+        q.insert(min(idx, len(q)), (name, value))
         return self.replace(query=q)
 
     def remove(
```

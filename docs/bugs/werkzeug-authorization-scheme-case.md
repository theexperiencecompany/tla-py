---
category: correctness
library: werkzeug
version: 3.1.9
stars: 6892
downloads: 229673619
verified: 2026-12-20
fix: "+1 −1"
engine: python
blocked: "Authorization defines __getattr__, which tla-py doesn't translate"
found_by: case-insensitive scheme contract
issue: none
issue_reason: skipped
---
# werkzeug `Authorization('Basic', ...)` emits parameters instead of a Basic token

`Authorization("Basic", {"username": "user", "password": "pass"}).to_header()` returns `"Basic username=user, password=pass"` instead of the Basic-encoded token `"Basic dXNlcjpwYXNz"`. The lowercase spelling `"basic"` produces the correct token, even though HTTP auth schemes are case-insensitive.

## The bug
`Authorization.__init__` stores `auth_type` unchanged, while `to_header` recognizes the Basic scheme with the case-sensitive test `self.type == "basic"`. Passing the conventional capitalized `"Basic"` falls through to the generic parameter dump branch and produces a malformed basic header. Confirmed on werkzeug 3.1.9.

## The model
The action builds Basic authorization with lowercase and capitalized scheme names; the invariant requires both to produce the same header. The source is [`src/werkzeug/datastructures/auth.py`](https://github.com/pallets/werkzeug/blob/0f43c6ebd426039e4b99ec22535c2c8a2ec2f69f/src/werkzeug/datastructures/auth.py).

```python
from typing import Literal
from werkzeug.datastructures import Authorization

checked = False
same = True

def encode(scheme: Literal["basic", "Basic"]) -> None:
    global checked, same
    checked = True
    expected = Authorization("basic", {"username": "user", "password": "pass"}).to_header()
    actual = Authorization(scheme, {"username": "user", "password": "pass"}).to_header()
    same = actual == expected

def scheme_case_is_ignored() -> bool:
    return not checked or same
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant scheme_case_is_ignored is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  checked = False
  same = True

State 2: <encode('Basic')>
  checked = True
  same = False

3 states generated, 3 distinct states found, 1 states left on queue.
The depth of the state graph search is 2. Finished in 0.01s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Normalize the authorization scheme to lowercase on construction. `src/werkzeug/datastructures/auth.py`
```diff
--- a/src/werkzeug/datastructures/auth.py
+++ b/src/werkzeug/datastructures/auth.py
@@ -46,7 +46,7 @@
         data: dict[str, str | None] | None = None,
         token: str | None = None,
     ) -> None:
-        self.type = auth_type
+        self.type = auth_type.lower()
         """The authorization scheme, like ``basic``, ``digest``, or ``bearer``."""
 
         if data is None:
```

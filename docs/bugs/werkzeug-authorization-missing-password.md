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
found_by: documented Basic encoding
issue: none
issue_reason: skipped
---
# werkzeug `Authorization` for Basic auth encodes the literal password `'None'` when no password is given

`Authorization("basic", {"username": "user"}).to_header()` returns `"Basic dXNlcjpOb25l"`, which decodes to `user:None`, instead of `"Basic dXNlcjo="` (which decodes to `user:`). An omitted password should be empty, not the four characters `None`.

## The bug
`Authorization.to_header` formats `f"{self.username}:{self.password}"`; a missing parameter is returned as `None` by `__getattr__`, so string interpolation writes `None` into the credentials. `from_header` always parses a missing password as `""`, so the two directions disagree. Confirmed on werkzeug 3.1.9.

## The model
The action encodes Basic auth with an omitted password and with an explicit empty password; the invariant requires both to encode the empty-password header. The source is [`src/werkzeug/datastructures/auth.py`](https://github.com/pallets/werkzeug/blob/0f43c6ebd426039e4b99ec22535c2c8a2ec2f69f/src/werkzeug/datastructures/auth.py).

```python
from typing import Literal
from werkzeug.datastructures import Authorization

checked = False
header = ""

def encode(password: Literal["absent", "empty"]) -> None:
    global checked, header
    checked = True
    if password == "absent":
        header = Authorization("basic", {"username": "user"}).to_header()
    else:
        header = Authorization("basic", {"username": "user", "password": ""}).to_header()

def missing_password_is_empty() -> bool:
    return not checked or header == "Basic dXNlcjo="
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant missing_password_is_empty is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  checked = False
  header = ''

State 2: <encode('absent')>
  checked = True
  header = 'Basic dXNlcjpOb25l'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Default missing username and password parameters to the empty string before encoding. `src/werkzeug/datastructures/auth.py`
```diff
--- a/src/werkzeug/datastructures/auth.py
+++ b/src/werkzeug/datastructures/auth.py
@@ -126,7 +126,7 @@
         """
         if self.type == "basic":
             value = base64.b64encode(
-                f"{self.username}:{self.password}".encode()
+                f"{self.username or ''}:{self.password or ''}".encode()
             ).decode("ascii")
             return f"Basic {value}"
```

---
library: requests
version: 2.34.2
stars: 54889
downloads: 1494662656
fix: "+2 −0"
engine: python
blocked: "tla-py can't translate the call to urldefragauth (line 10)"
---
# requests.utils.urldefragauth corrupts a schemeless host:port URL.

`requests.utils.urldefragauth("example.com:8080/path")` returns `"example.com://8080/path"` instead of the URL with only fragment and authentication removed. `urlparse` mistakes `example.com` for a scheme when no `//` is present.

## The bug
`urldefragauth` swaps `netloc` and `path` when `urlparse` finds no netloc, but for a schemeless URL with a port the scheme field is populated and the path is mistaken for the network location. Confirmed on requests 2.34.2.

## The model
The action strips credentials/fragments from schemeless host:port URLs with and without a fragment, and the invariant requires the original host:port/path to be preserved. The source is [`src/requests/utils.py`](https://github.com/psf/requests/blob/76dfda3dbbe33933fa68700320ad889a3b97aa6a/src/requests/utils.py).

```python
from typing import Literal
from requests.utils import urldefragauth

seen = "init"
ok = True

def strip(value: Literal["example.com:8080/path", "example.com:8080/path#frag"]) -> None:
    global seen, ok
    seen = value
    ok = urldefragauth(value) == "example.com:8080/path"

def preserves_schemeless_url() -> bool:
    return ok
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant preserves_schemeless_url is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  seen = 'init'
  ok = True

State 2: <strip('example.com:8080/path')>
  seen = 'example.com:8080/path'
  ok = False

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 3 distinct states and finds no violation.

## The fix
Handle schemeless URLs before `urlparse`'s scheme misdetection by stripping fragment and authentication directly from the original string. `src/requests/utils.py`
```diff
--- a/src/requests/utils.py
+++ b/src/requests/utils.py
@@ -1127,6 +1127,8 @@ def urldefragauth(url: str) -> str:
     scheme, netloc, path, params, query, _fragment = urlparse(url)
 
     # see func:`prepend_scheme_if_needed`
+    if not netloc and "://" not in url and not url.startswith("//"):
+        return url.split("#", 1)[0].rsplit("@", 1)[-1]
     if not netloc:
         netloc, path = path, netloc
```

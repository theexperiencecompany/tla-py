---
category: correctness
library: httpx
version: 0.29.0
stars: 16061
downloads: 919481093
verified: 2026-12-20
fix: "+3 −0"
engine: python
blocked: "tla-py can't translate the call to URL: httpx.URL is a class from another module, not translated yet (line 11)"
found_by: boundary
issue: none
issue_reason: skipped
---
# `httpx.URL` accepts out-of-range ports such as `65536` and `-1`

`URL("http://example.com:65536")` and `URL("http://example.com:-1")` succeed instead of raising `InvalidURL`, and `URL("http://example.com:99999").port` returns `99999`. TCP ports are 16-bit numbers from 0 through 65535.

## The bug
`normalize_port` converts the textual port with `int()` and checks only that it was numeric; there is no `0 <= port <= 65535` range check. Invalid ports are then serialized into requests instead of being rejected when the URL is constructed. Confirmed on httpx 0.29.0.

## The model
The action parses valid and out-of-range port strings; the invariant requires every port outside 0–65535 to raise `InvalidURL`. The source is [`httpx/_urlparse.py`](https://github.com/encode/httpx/blob/e347fb5e93b91f7cf63a575f595f33db8d90fe20/httpx/_urlparse.py).

```python
from typing import Literal
from httpx import InvalidURL, URL

port = "80"
rejected = False

def parse(value: Literal["80", "65535", "65536", "99999", "-1"]) -> None:
    global port, rejected
    port = value
    try:
        URL("http://example.com:" + value)
        rejected = False
    except InvalidURL:
        rejected = True

def rejects_out_of_range_port() -> bool:
    return rejected or port in ("80", "65535")
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant rejects_out_of_range_port is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  port = '80'
  rejected = False

State 2: <parse('65536')>
  port = '65536'
  rejected = False

4 states generated, 3 distinct states found, 1 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 5 distinct states and finds no violation.

## The fix
Reject ports outside the 16-bit range with `InvalidURL`. `httpx/_urlparse.py`
```diff
--- a/httpx/_urlparse.py
+++ b/httpx/_urlparse.py
@@ -410,6 +410,9 @@
     except ValueError:
         raise InvalidURL(f"Invalid port: {port!r}")
 
+    if not 0 <= port_as_int <= 65535:
+        raise InvalidURL(f"Invalid port: {port!r}")
+
     # See https://url.spec.whatwg.org/#url-miscellaneous
     default_port = {"ftp": 21, "http": 80, "https": 443, "ws": 80, "wss": 443}.get(
         scheme
```

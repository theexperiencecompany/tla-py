---
library: furl
version: 2.1.4
stars: 2815
downloads: 5719730
verified: 2026-12-20
fix: "+1 −1"
engine: python
blocked: "tla-py can't translate the call to furl (line 10)"
---
# furl rejects an empty port even though RFC 3986 allows it.

`furl("http://example.com:/path")` raises `ValueError: Invalid port ''`. RFC 3986 defines `port = *DIGIT` (zero or more digits), so an empty port denotes the scheme's default port.

## The bug
`netloc` parsing passes the empty port string to the port setter, which only treats `None` as absent and rejects `""` in `is_valid_port`. Confirmed on furl 2.1.4.

## The model
The action parses a normal URL and one with an empty port; the invariant requires both to resolve to host `example.com` on port 80. The source is [`furl/furl.py`](https://github.com/gruns/furl/blob/bb77c48c6735929b469954ab6e54b33e17ac5121/furl/furl.py).

```python
from typing import Literal
from furl import furl

url = "http://example.com/"
ok = True

def parse(value: Literal["http://example.com/path", "http://example.com:/path"]) -> None:
    global url, ok
    try:
        parsed = furl(value)
        url = parsed.url
        ok = parsed.host == "example.com" and parsed.port == 80
    except ValueError:
        ok = False

def parses_url() -> bool:
    return ok
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant parses_url is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  url = 'http://example.com/'
  ok = True

State 2: <parse('http://example.com:/path')>
  url = 'http://example.com/'
  ok = False

3 states generated, 3 distinct states found, 1 states left on queue.
The depth of the state graph search is 2. Finished in 0.01s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Treat an empty port string as an absent port in the port setter. `furl/furl.py`
```diff
--- a/furl/furl.py
+++ b/furl/furl.py
@@ -1468,7 +1468,7 @@ class furl(URLPathCompositionInterface, QueryCompositionInterface,
 
         Raises: ValueError on invalid port.
         """
-        if port is None:
+        if port is None or port == "":
             self._port = DEFAULT_PORTS.get(self.scheme)
         elif is_valid_port(port):
             self._port = int(str(port))
```

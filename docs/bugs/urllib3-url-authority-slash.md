---
category: correctness
library: urllib3
version: 2.8.1
stars: 4093
downloads: 1604159321
verified: 2026-12-20
fix: "+2 −0"
engine: python
blocked: "in urllib3.util.url._encode_invalid_chars: tla-py can't translate the call to map: builtins.map is a class from another module, not translated yet (line 296)"
found_by: round trip
issue: none
issue_reason: skipped
---
# urllib3 `Url.url` omits the `//` before an authority when there is no scheme, breaking userinfo round trips

`parse_url("//user:pass@example.com/a").url` returns `"user:pass@example.com/a"`; parsing that string again treats `user` as the scheme, `pass@example.com` as the path, and loses the host and auth. `Url.url`'s docstring promises the result round-trips with `parse_url` equivalently by the RFC.

## The bug
`Url.url` emits `//` only as part of `scheme://`. A protocol-relative URL has a scheme of `None` but a non-empty authority, so the serialized output drops the authority marker. When the authority contains a colon in userinfo, the reparsed string becomes a completely different URL. Confirmed on urllib3 2.8.1.

## The model
The action parses an absolute URL and a protocol-relative URL with credentials, serializes each with `.url`, and reparses it; the invariant requires all components to match after the round trip. The source is [`src/urllib3/util/url.py`](https://github.com/urllib3/urllib3/blob/2cb4be9effbdb919d95b20b7142d71826f5d103b/src/urllib3/util/url.py).

```python
from typing import Literal
from urllib3.util import parse_url

checked = False
roundtrips = True

def parse(value: Literal["http://user:pass@example.com/a", "//user:pass@example.com/a"]) -> None:
    global checked, roundtrips
    checked = True
    first = parse_url(value)
    second = parse_url(first.url)
    roundtrips = (
        first.scheme == second.scheme
        and first.auth == second.auth
        and first.host == second.host
        and first.port == second.port
        and first.path == second.path
        and first.query == second.query
        and first.fragment == second.fragment
    )

def url_property_roundtrips() -> bool:
    return not checked or roundtrips
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant url_property_roundtrips is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  checked = False
  roundtrips = True

State 2: <parse('//user:pass@example.com/a')>
  checked = True
  roundtrips = False

3 states generated, 3 distinct states found, 1 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Emit the `//` authority marker when the scheme is absent but an authority component is present. `src/urllib3/util/url.py`
```diff
--- a/src/urllib3/util/url.py
+++ b/src/urllib3/util/url.py
@@ -241,6 +241,8 @@
         # We use "is not None" we want things to happen with empty strings (or 0 port)
         if scheme is not None:
             url += scheme + "://"
+        elif auth is not None or host is not None or port is not None:
+            url += "//"
         if auth is not None:
             url += auth + "@"
         if host is not None:
```

---
library: cpython
version: 3.15.3
stars: 76868
downloads: n/a (stdlib)
verified: 2026-12-20
fix: "+1 −1"
engine: python
blocked: "tla-py can't translate the method .RobotFileParser (line 10)"
---
# urllib.robotparser matches robots rules against URL fragments.

`RobotFileParser` with `Disallow: /*private` returns `can_fetch("*", "http://x/public#/private") == False`. Fragments are never sent to HTTP servers and are not part of the robots.txt path; the path here is `/public`.

## The bug
`can_fetch` rebuilds the URL from `parsed_url[2:]`, which includes the fragment, before matching rules. Confirmed on CPython 3.15.3.

## The model
The action parses a rule matching `private` and asks whether a public path with a fragment is allowed; the invariant requires the fragment to be ignored. The source is [`Lib/urllib/robotparser.py`](https://github.com/python/cpython/blob/d12b43d64556ac38dedfbebea2de99d73e624294/Lib/urllib/robotparser.py).

```python
from typing import Literal
import urllib.robotparser

allowed = True
checked = False

def can_fetch(url: Literal["http://x/public#/private"]) -> None:
    global allowed, checked
    checked = True
    parser = urllib.robotparser.RobotFileParser()
    parser.parse(["User-agent: *", "Disallow: /*private"])
    allowed = parser.can_fetch("*", url)

def fragment_is_not_sent_to_server() -> bool:
    return allowed
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant fragment_is_not_sent_to_server is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  allowed = True
  checked = False

State 2: <can_fetch('http://x/public#/private')>
  allowed = False
  checked = True

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Reconstruct the URL with an empty fragment component. `Lib/urllib/robotparser.py`
```diff
--- a/Lib/urllib/robotparser.py
+++ b/Lib/urllib/robotparser.py
@@ -217,7 +217,7 @@
         # TODO: The private API is used in order to preserve an empty query.
         # This is temporary until the public API starts supporting this feature.
         parsed_url = urllib.parse._urlsplit(url, '')
-        url = urllib.parse._urlunsplit(None, None, *parsed_url[2:])
+        url = urllib.parse._urlunsplit(None, None, parsed_url[2], parsed_url[3], '')
         url = normalize_uri(url)
         if not url:
             url = "/"
```

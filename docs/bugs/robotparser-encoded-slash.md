---
library: cpython
version: 3.15.3
stars: 76868
downloads: n/a (stdlib)
verified: 2026-12-20
fix: "+10 −2"
category: correctness
logo: python
engine: python
blocked: "tla-py can't translate the method .RobotFileParser (line 10)"
issue: python/cpython#164087
---
# urllib.robotparser decodes percent-encoded slashes when normalizing paths.

<!-- status:start -->
<div class="bug-status-block" markdown>

<span class="gh-open">:octicons-issue-opened-16:</span> Issue [python/cpython#164087](https://github.com/python/cpython/issues/164087) <span class="gh-muted">· open</span>

<span class="gh-muted">:octicons-git-pull-request-16: No pull request fixes this yet</span>

</div>

<!-- status:end -->

With `Disallow: /a/b`, `can_fetch("*", "http://x/a%2Fb")` returns False. A percent-encoded slash (`%2F`) is a reserved octet and identifies a different path than `/a/b`; RFC 9309 normalization only decodes unreserved characters.

## The bug
`normalize` calls `urllib.parse.unquote` and then `quote` with its default safe set including `/`, turning `%2F` into `/` and collapsing two distinct paths. Confirmed on CPython 3.15.3.

## The model
The action loads `Disallow: /a/b` and checks the encoded-slash path `/a%2Fb`; the invariant requires it to remain allowed. The source is [`Lib/urllib/robotparser.py`](https://github.com/python/cpython/blob/d12b43d64556ac38dedfbebea2de99d73e624294/Lib/urllib/robotparser.py).

```python
from typing import Literal
import urllib.robotparser

allowed = True
checked = False

def can_fetch(url: Literal["http://x/a%2Fb"]) -> None:
    global allowed, checked
    checked = True
    parser = urllib.robotparser.RobotFileParser()
    parser.parse(["User-agent: *", "Disallow: /a/b"])
    allowed = parser.can_fetch("*", url)

def encoded_slash_is_a_different_path() -> bool:
    return allowed
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant encoded_slash_is_a_different_path is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  allowed = True
  checked = False

State 2: <can_fetch('http://x/a%2Fb')>
  allowed = False
  checked = True

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Normalize percent escapes by decoding only unreserved octets and preserving reserved escapes. `Lib/urllib/robotparser.py`
```diff
--- a/Lib/urllib/robotparser.py
+++ b/Lib/urllib/robotparser.py
@@ -358,8 +358,16 @@
 
 
 def normalize(path):
-    unquoted = urllib.parse.unquote(path, errors='surrogateescape')
-    return urllib.parse.quote(unquoted, errors='surrogateescape')
+    unreserved = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~'
+    parts = re.split(r'(%[0-9A-Fa-f]{2})', path)
+    result = []
+    for part in parts:
+        if len(part) == 3 and part[0] == '%':
+            char = chr(int(part[1:], 16))
+            result.append(char if char in unreserved else '%' + part[1:].upper())
+        else:
+            result.append(urllib.parse.quote(part, errors='surrogateescape'))
+    return ''.join(result)
 
 def normalize_uri(path):
     path, sep, query = path.partition('?')
```

---
library: furl
version: 2.1.4
stars: 2815
downloads: 5719730
verified: 2026-12-20
fix: "+1 −1"
engine: python
blocked: "tla-py can't translate the call to furl (line 9)"
---
# furl accepts spaces and backslashes in hostnames without raising.

`furl("http://exa mple.com/")` and `furl("http://exa\\mple.com/")` produce URL objects whose host contains a space or backslash. Those characters are not valid in an RFC 3986 host, and the `host` property is documented to raise `ValueError` on an invalid host.

## The bug
`INVALID_HOST_CHARS` omits space and backslash, so `is_valid_host` accepts them; the resulting URL string is malformed. Confirmed on furl 2.1.4.

## The model
The action parses a normal host and the two invalid hosts, and the invariant requires either rejection or a non-empty host containing neither space nor backslash. The source is [`furl/furl.py`](https://github.com/gruns/furl/blob/bb77c48c6735929b469954ab6e54b33e17ac5121/furl/furl.py).

```python
from typing import Literal
from furl import furl

host = "example.com"

def parse(value: Literal["http://example.com/", "http://exa mple.com/", "http://exa\\mple.com/"]) -> None:
    global host
    try:
        host = furl(value).host
    except ValueError:
        host = "rejected"

def host_characters_valid() -> bool:
    return host == "rejected" or (bool(host) and " " not in host and "\\" not in host)
```

## What tla-py found
```text
Checking model.py: 1 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant host_characters_valid is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  host = 'example.com'

State 2: <parse('http://exa mple.com/')>
  host = 'exa mple.com'

3 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.01s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Add space and backslash to `INVALID_HOST_CHARS`. `furl/furl.py`
```diff
--- a/furl/furl.py
+++ b/furl/furl.py
@@ -202,7 +202,7 @@
 #   scheme      = ALPHA *( ALPHA / DIGIT / "+" / "-" / "." )
 #
 PERCENT_REGEX = r'\%[a-fA-F\d][a-fA-F\d]'
-INVALID_HOST_CHARS = '!@#$%^&\'\"*()+=:;/'
+INVALID_HOST_CHARS = '!@#$%^&\'\"*()+=:;/ \\'
 
 
 @static_vars(regex=re.compile(
```

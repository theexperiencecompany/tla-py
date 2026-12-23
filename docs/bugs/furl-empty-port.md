---
library: furl
version: 2.1.4
stars: 2815
downloads: 5719730
verified: 2026-12-20
fix: "+1 −1"
category: correctness
engine: python
blocked: "tla-py can't translate the call to furl (line 10)"
issue: gruns/furl#229
---
# furl rejects an empty port even though RFC 3986 allows it.

<!-- status:start -->
<div class="bug-status-block" markdown>

<span class="gh-open">:octicons-issue-opened-16:</span> Issue [gruns/furl#229](https://github.com/gruns/furl/issues/229) <span class="gh-muted">· open</span>

<span class="gh-open">:octicons-git-pull-request-16:</span> Pull request [gruns/furl#231](https://github.com/gruns/furl/pull/231) <span class="gh-muted">· open · by</span> [@Hugohong258](https://github.com/Hugohong258) <span class="gh-muted">·</span> <span class="fix-add">+16</span> <span class="fix-del">−1</span>

<span class="gh-open">:octicons-git-pull-request-16:</span> Pull request [gruns/furl#233](https://github.com/gruns/furl/pull/233) <span class="gh-muted">· open · by</span> [@OnlineBunker](https://github.com/OnlineBunker) <span class="gh-muted">·</span> <span class="fix-add">+20</span> <span class="fix-del">−1</span>

</div>

??? note pr-diff "Diff of #231"

    ```diff
    diff --git a/furl/furl.py b/furl/furl.py
    index cd6d710..db0e756 100644
    --- a/furl/furl.py
    +++ b/furl/furl.py
    @@ -1531,7 +1531,8 @@ def netloc(self, netloc):
             # Avoid side effects by assigning self.port before self.host so
             # that if an exception is raised when assigning self.port,
             # self.host isn't updated.
    -        self.port = port  # Raises ValueError on invalid port.
    +        # An empty port in the authority is equivalent to an omitted port.
    +        self.port = port or None
             self.host = host
             self.username = None if username is None else unquote(username)
             self.password = None if password is None else unquote(password)
    diff --git a/tests/test_furl.py b/tests/test_furl.py
    index bc268c8..958e6d6 100644
    --- a/tests/test_furl.py
    +++ b/tests/test_furl.py
    @@ -1740,6 +1740,20 @@ def test_origin(self):
             with self.assertRaises(ValueError):
                 f.origin = 'http://pump2pump.org:777777777777'
     
    +    def test_empty_port_in_netloc(self):
    +        for url, port in [('http://example.com:/path', 80),
    +                          ('https://[::1]:/path', 443),
    +                          ('//example.com:/path', None)]:
    +            f = furl.furl(url)
    +            assert f.port == port
    +            assert f.url == url.replace(':/path', '/path')
    +
    +        f = furl.furl('https://example.com:1234/')
    +        f.netloc = 'example.com:'
    +        assert f.port == 443
    +        with self.assertRaises(ValueError):
    +            f.port = ''
    +
         def test_ports(self):
             # Default port values.
             assert furl.furl('http://www.pumps.com/').port == 80
    ```

    [Full diff on GitHub](https://github.com/gruns/furl/pull/231.diff)

??? note pr-diff "Diff of #233"

    ```diff
    diff --git a/furl/furl.py b/furl/furl.py
    index cd6d710..faddd31 100644
    --- a/furl/furl.py
    +++ b/furl/furl.py
    @@ -1528,10 +1528,12 @@ def netloc(self, netloc):
             else:
                 host = netloc
     
    +        # An empty port is valid per RFC 3986 (port = *DIGIT) and means the
    +        # scheme's default port, so it is handled like an absent port.
             # Avoid side effects by assigning self.port before self.host so
             # that if an exception is raised when assigning self.port,
             # self.host isn't updated.
    -        self.port = port  # Raises ValueError on invalid port.
    +        self.port = port if port else None  # Raises ValueError on bad ports.
             self.host = host
             self.username = None if username is None else unquote(username)
             self.password = None if password is None else unquote(password)
    diff --git a/tests/test_furl.py b/tests/test_furl.py
    index bc268c8..8ed1cda 100644
    --- a/tests/test_furl.py
    +++ b/tests/test_furl.py
    @@ -1740,6 +1740,23 @@ def test_origin(self):
             with self.assertRaises(ValueError):
                 f.origin = 'http://pump2pump.org:777777777777'
     
    +    def test_empty_port(self):
    +        # RFC 3986 defines port as *DIGIT, so an empty port is valid and
    +        # means the scheme's default port.
    +        f = furl.furl('http://www.pumps.com:/path')
    +        assert f.host == 'www.pumps.com'
    +        assert f.port == 80
    +        assert f.url == 'http://www.pumps.com/path'
    +
    +        f = furl.furl('undefined://www.pumps.com:/path')
    +        assert f.port is None
    +        assert f.url == 'undefined://www.pumps.com/path'
    +
    +        # An explicit port is untouched.
    +        assert furl.furl('http://www.pumps.com:9000/').url == (
    +            'http://www.pumps.com:9000/'
    +        )
    +
         def test_ports(self):
             # Default port values.
             assert furl.furl('http://www.pumps.com/').port == 80
    ```

    [Full diff on GitHub](https://github.com/gruns/furl/pull/233.diff)

<!-- status:end -->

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

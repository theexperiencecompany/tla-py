---
library: furl
version: 2.1.4
stars: 2815
downloads: 5719730
verified: 2026-12-20
fix: "+1 −1"
category: correctness
engine: python
blocked: "tla-py can't translate the call to furl (line 9)"
issue: gruns/furl#230
---
# furl accepts spaces and backslashes in hostnames without raising.

<!-- status:start -->
<div class="bug-status-block" markdown>

<span class="gh-open">:octicons-issue-opened-16:</span> Issue [gruns/furl#230](https://github.com/gruns/furl/issues/230) <span class="gh-muted">· open</span>

<span class="gh-open">:octicons-git-pull-request-16:</span> Pull request [gruns/furl#232](https://github.com/gruns/furl/pull/232) <span class="gh-muted">· open · by</span> [@aryanranderiya](https://github.com/aryanranderiya) <span class="gh-muted">·</span> <span class="fix-add">+8</span> <span class="fix-del">−1</span>

<span class="gh-open">:octicons-git-pull-request-16:</span> Pull request [gruns/furl#234](https://github.com/gruns/furl/pull/234) <span class="gh-muted">· open · by</span> [@OnlineBunker](https://github.com/OnlineBunker) <span class="gh-muted">·</span> <span class="fix-add">+33</span> <span class="fix-del">−2</span>

</div>

??? note pr-diff "Diff of #232"

    ```diff
    diff --git a/furl/furl.py b/furl/furl.py
    index cd6d710..608c109 100644
    --- a/furl/furl.py
    +++ b/furl/furl.py
    @@ -202,7 +202,7 @@ def quote_fn(s, dont_quote):
     #   scheme      = ALPHA *( ALPHA / DIGIT / "+" / "-" / "." )
     #
     PERCENT_REGEX = r'\%[a-fA-F\d][a-fA-F\d]'
    -INVALID_HOST_CHARS = '!@#$%^&\'\"*()+=:;/'
    +INVALID_HOST_CHARS = '!@#$%^&\'\"*()+=:;/ \\'
     
     
     @static_vars(regex=re.compile(
    diff --git a/tests/test_furl.py b/tests/test_furl.py
    index bc268c8..fe94ab3 100644
    --- a/tests/test_furl.py
    +++ b/tests/test_furl.py
    @@ -1676,6 +1676,13 @@ def test_hosts(self):
                 with self.assertRaises(ValueError):
                     f = furl.furl('http://google.com/').set(host=host)
     
    +    def test_invalid_host_characters(self):
    +        for host in ['exa mple.com', 'exa\\mple.com']:
    +            with self.assertRaises(ValueError):
    +                furl.furl('http://%s/' % host)
    +            with self.assertRaises(ValueError):
    +                furl.furl('http://example.com/').set(host=host)
    +
         def test_netloc(self):
             f = furl.furl('http://pumps.com/')
             netloc = '1.2.3.4.5.6:999'
    ```

    [Full diff on GitHub](https://github.com/gruns/furl/pull/232.diff)

??? note pr-diff "Diff of #234"

    ```diff
    diff --git a/furl/furl.py b/furl/furl.py
    index cd6d710..47d5835 100644
    --- a/furl/furl.py
    +++ b/furl/furl.py
    @@ -202,7 +202,9 @@ def quote_fn(s, dont_quote):
     #   scheme      = ALPHA *( ALPHA / DIGIT / "+" / "-" / "." )
     #
     PERCENT_REGEX = r'\%[a-fA-F\d][a-fA-F\d]'
    -INVALID_HOST_CHARS = '!@#$%^&\'\"*()+=:;/'
    +# RFC 3986 does not allow a space or a backslash in a host, and neither is
    +# part of a reg-name or an IP literal.
    +INVALID_HOST_CHARS = '!@#$%^&\'\"*()+=:;/ \\'
     
     
     @static_vars(regex=re.compile(
    @@ -1528,10 +1530,12 @@ def netloc(self, netloc):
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
    index bc268c8..e37261f 100644
    --- a/tests/test_furl.py
    +++ b/tests/test_furl.py
    @@ -1740,6 +1740,33 @@ def test_origin(self):
             with self.assertRaises(ValueError):
                 f.origin = 'http://pump2pump.org:777777777777'
     
    +    def test_invalid_host_characters(self):
    +        # RFC 3986 allows neither a space nor a backslash in a host
    +        for bad in ('http://exa mple.com/', 'http://exa\\mple.com/'):
    +            with self.assertRaises(ValueError):
    +                furl.furl(bad)
    +
    +        # ordinary hosts are untouched
    +        assert furl.furl('http://example.com/').host == 'example.com'
    +        assert furl.furl('http://127.0.0.1:3000/').host == '127.0.0.1'
    +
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

    [Full diff on GitHub](https://github.com/gruns/furl/pull/234.diff)

<!-- status:end -->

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

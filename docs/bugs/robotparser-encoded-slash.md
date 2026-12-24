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
# `urllib.robotparser` decodes percent-encoded slashes when normalizing paths

<!-- status:start -->
<div class="bug-status-block" markdown>

<span class="gh-open">:octicons-issue-opened-16:</span> Issue [python/cpython#164087](https://github.com/python/cpython/issues/164087) <span class="gh-muted">· open</span>

<span class="gh-open">:octicons-git-pull-request-16:</span> Pull request [python/cpython#164128](https://github.com/python/cpython/pull/164128) <span class="gh-muted">· open · by</span> [@Shiva-Chunbuk](https://github.com/Shiva-Chunbuk) <span class="gh-muted">·</span> <span class="fix-add">+26</span> <span class="fix-del">−10</span>

</div>

??? note pr-diff "Diff of #164128"

    ```diff
    diff --git a/Lib/test/test_robotparser.py b/Lib/test/test_robotparser.py
    index 504180a282da370..096a39ef0fedb64 100644
    --- a/Lib/test/test_robotparser.py
    +++ b/Lib/test/test_robotparser.py
    @@ -547,6 +547,8 @@ class PercentEncodingTest(BaseRobotTest, unittest.TestCase):
             '/p1%2525xy', '/p2%f0', '/p3%2525xy', '/p4%xy', '/p4%25xy',
             '/question?q=v',
             '/dollar', '/asterisk',
    +        '/sub%2Fdir', '/sub%2fdir',
    +        '/slash/', '/slash%252F',
             '/query/eq?q=v',
             '/query/amp?q=v&a',
         ]
    @@ -570,15 +572,15 @@ class PercentEncodingTest(BaseRobotTest, unittest.TestCase):
             '/hash#f', '/hash%23f',
             '/dollar$', '/dollar%24',
             '/asterisk*', '/asterisk%2A',
    -        '/sub/dir', '/sub%2Fdir',
    -        '/slash%2F', '/slash/',
    +        '/sub/dir',
    +        '/slash%2F', '/slash%2f',
             '/query/question?q=?', '/query/question?q=%3F',
             '/query/raw/question?q=?', '/query/raw/question?q=%3F',
             '/query/eq?q%3Dv',
             '/query/amp?q=v%26a',
         ]
         # other reserved characters
    -    for c in ":/#[]@!$&'()*+,;=":
    +    for c in ":#[]@!$&'()*+,;=":
             robots_txt += f'Disallow: /raw{c}\nDisallow: /pc%{ord(c):02X}\n'
             bad.append(f'/raw{c}')
             bad.append(f'/raw%{ord(c):02X}')
    @@ -729,7 +731,8 @@ def testRead(self):
             self.assertTrue(parser.can_fetch(agent, url + '/non-utf8/'))
             self.assertFalse(parser.can_fetch(agent, url + '/non-utf8/%F0'))
             self.assertFalse(parser.can_fetch(agent, url + '/non-utf8/\U0001f40d'))
    -        self.assertFalse(parser.can_fetch(agent, url + '/%2F[spam]/path'))
    +        self.assertFalse(parser.can_fetch(agent, url + '//[spam]/path'))
    +        self.assertTrue(parser.can_fetch(agent, url + '/%2F[spam]/path'))
     
     
     class HttpErrorsTestCase(BaseLocalNetworkTestCase, unittest.TestCase):
    diff --git a/Lib/urllib/robotparser.py b/Lib/urllib/robotparser.py
    index d50cb70e03813ea..e5130e4c0f45c1c 100644
    --- a/Lib/urllib/robotparser.py
    +++ b/Lib/urllib/robotparser.py
    @@ -214,10 +214,14 @@ def can_fetch(self, useragent, url):
             # calls can_fetch() before calling read().
             if not self.last_checked:
                 return False
    -        # TODO: The private API is used in order to preserve an empty query.
    -        # This is temporary until the public API starts supporting this feature.
    -        parsed_url = urllib.parse._urlsplit(url, '')
    -        url = urllib.parse._urlunsplit(None, None, *parsed_url[2:])
    +        # Keep leading slashes intact: urlunsplit() adds two more to a
    +        # path starting with '//' when the authority is absent.
    +        parsed = urllib.parse.urlsplit(url, missing_as_none=True)
    +        url = parsed.path
    +        if parsed.query is not None:
    +            url += '?' + parsed.query
    +        if parsed.fragment is not None:
    +            url += '#' + parsed.fragment
             url = normalize_uri(url)
             if not url:
                 url = "/"
    @@ -358,8 +362,15 @@ def allowance(self, filename):
     
     
     def normalize(path):
    -    unquoted = urllib.parse.unquote(path, errors='surrogateescape')
    -    return urllib.parse.quote(unquoted, errors='surrogateescape')
    +    if '%' not in path:
    +        return urllib.parse.quote(path, errors='surrogateescape')
    +    # Normalize each segment separately so %2F stays within the segment
    +    # (RFC 9309, section 2.2.2).
    +    segments = path.encode('utf-8', 'surrogateescape').split(b'/')
    +    return '/'.join(
    +        urllib.parse.quote_from_bytes(urllib.parse.unquote_to_bytes(s), safe='')
    +        for s in segments
    +    )
    ... 11 more lines, see the full diff on GitHub
    ```

    [Full diff on GitHub](https://github.com/python/cpython/pull/164128.diff)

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

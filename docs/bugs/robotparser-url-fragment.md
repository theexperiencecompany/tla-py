---
library: cpython
version: 3.15.3
stars: 76868
downloads: n/a (stdlib)
verified: 2026-12-20
fix: "+1 −1"
category: correctness
logo: python
engine: python
blocked: "tla-py can't translate the method .RobotFileParser (line 10)"
issue: python/cpython#164088
---
# `urllib.robotparser` matches robots rules against URL fragments

<!-- status:start -->
<div class="bug-status-block" markdown>

<span class="gh-open">:octicons-issue-opened-16:</span> Issue [python/cpython#164088](https://github.com/python/cpython/issues/164088) <span class="gh-muted">· open</span>

<span class="gh-open">:octicons-git-pull-request-16:</span> Pull request [python/cpython#164097](https://github.com/python/cpython/pull/164097) <span class="gh-muted">· open · by</span> [@devashish10079](https://github.com/devashish10079) <span class="gh-muted">·</span> <span class="fix-add">+19</span> <span class="fix-del">−4</span>

</div>

??? note pr-diff "Diff of #164097"

    ```diff
    diff --git a/Lib/test/test_robotparser.py b/Lib/test/test_robotparser.py
    index 504180a282da370..7ab26ac1b32722b 100644
    --- a/Lib/test/test_robotparser.py
    +++ b/Lib/test/test_robotparser.py
    @@ -511,6 +511,15 @@ class DisallowQueryStringTest(BaseRobotTest, unittest.TestCase):
                '/yet/one/path?name=value&more']
     
     
    +class URLFragmentTest(BaseRobotTest, unittest.TestCase):
    +    robots_txt = """\
    +User-agent: *
    +Disallow: /*private
    +"""
    +    good = ['https://example.com/public#/private']
    +    bad = ['https://example.com/public/private']
    +
    +
     class PercentEncodingTest(BaseRobotTest, unittest.TestCase):
         robots_txt = """\
     User-agent: *
    @@ -545,7 +554,7 @@ class PercentEncodingTest(BaseRobotTest, unittest.TestCase):
             '/u2/%F0', '/u2/%f0',
             '/u3/%F0', '/u3/%f0',
             '/p1%2525xy', '/p2%f0', '/p3%2525xy', '/p4%xy', '/p4%25xy',
    -        '/question?q=v',
    +        '/question?q=v', '/hash#f',
             '/dollar', '/asterisk',
             '/query/eq?q=v',
             '/query/amp?q=v&a',
    @@ -567,7 +576,7 @@ class PercentEncodingTest(BaseRobotTest, unittest.TestCase):
             '/john%20doe', '/john doe',
             '/trailingspace%20', '/trailingspace ',
             '/question%3Fq=v',
    -        '/hash#f', '/hash%23f',
    +        '/hash%23f',
             '/dollar$', '/dollar%24',
             '/asterisk*', '/asterisk%2A',
             '/sub/dir', '/sub%2Fdir',
    @@ -582,7 +591,10 @@ class PercentEncodingTest(BaseRobotTest, unittest.TestCase):
             robots_txt += f'Disallow: /raw{c}\nDisallow: /pc%{ord(c):02X}\n'
             bad.append(f'/raw{c}')
             bad.append(f'/raw%{ord(c):02X}')
    -        bad.append(f'/pc{c}')
    +        if c == '#':
    +            good.append(f'/pc{c}')
    +        else:
    +            bad.append(f'/pc{c}')
             bad.append(f'/pc%{ord(c):02X}')
     
     
    diff --git a/Lib/urllib/robotparser.py b/Lib/urllib/robotparser.py
    index d50cb70e03813ea..6194fe6815dbb89 100644
    --- a/Lib/urllib/robotparser.py
    +++ b/Lib/urllib/robotparser.py
    @@ -217,7 +217,9 @@ def can_fetch(self, useragent, url):
             # TODO: The private API is used in order to preserve an empty query.
             # This is temporary until the public API starts supporting this feature.
             parsed_url = urllib.parse._urlsplit(url, '')
    -        url = urllib.parse._urlunsplit(None, None, *parsed_url[2:])
    +        url = urllib.parse._urlunsplit(
    +            None, None, parsed_url[2], parsed_url[3], None
    +        )
             url = normalize_uri(url)
             if not url:
                 url = "/"
    diff --git a/Misc/NEWS.d/next/Library/2026-12-20-04-20-00.gh-issue-164088.RobotFrag.rst b/Misc/NEWS.d/next/Library/2026-12-20-04-20-00.gh-issue-164088.RobotFrag.rst
    new file mode 100644
    index 000000000000000..ca3a82c5e182ed7
    --- /dev/null
    +++ b/Misc/NEWS.d/next/Library/2026-12-20-04-20-00.gh-issue-164088.RobotFrag.rst
    @@ -0,0 +1 @@
    +Fix :class:`urllib.robotparser.RobotFileParser` to ignore URL fragments when matching rules.
    ```

    [Full diff on GitHub](https://github.com/python/cpython/pull/164097.diff)

<!-- status:end -->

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

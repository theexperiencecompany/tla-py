---
library: cpython
version: 3.15.3
stars: 76868
downloads: n/a (stdlib)
verified: 2026-12-20
fix: "+3 −1"
category: correctness
logo: python
featured: true
engine: python
blocked: "tla-py can't translate the method .getaddresses (line 10)"
issue: python/cpython#164086
---
# `email.utils.getaddresses` drops an address when a `strict` header has a trailing comma

<!-- status:start -->
<div class="bug-status-block" markdown>

<span class="gh-open">:octicons-issue-opened-16:</span> Issue [python/cpython#164086](https://github.com/python/cpython/issues/164086) <span class="gh-muted">· open</span>

<span class="gh-open">:octicons-git-pull-request-16:</span> Pull request [python/cpython#164127](https://github.com/python/cpython/pull/164127) <span class="gh-muted">· open · by</span> [@Shiva-Chunbuk](https://github.com/Shiva-Chunbuk) <span class="gh-muted">·</span> <span class="fix-add">+24</span> <span class="fix-del">−0</span>

</div>

??? note pr-diff "Diff of #164127"

    ```diff
    diff --git a/Lib/email/utils.py b/Lib/email/utils.py
    index 959cf41aa7ef899..d4641a482a53528 100644
    --- a/Lib/email/utils.py
    +++ b/Lib/email/utils.py
    @@ -187,6 +187,9 @@ def getaddresses(fieldvalues, *, strict=True):
             v = _strip_quoted_realnames(v)
             # Expected number of addresses: 1 + number of commas
             n += 1 + v.count(',')
    +    # The parser consumes a final comma without starting another address.
    +    if addr.endswith(','):
    +        n -= 1
         if len(result) != n:
             return [('', '')]
     
    diff --git a/Lib/test/test_email/test_email.py b/Lib/test/test_email/test_email.py
    index b526952d03037d3..17e981b66554a49 100644
    --- a/Lib/test/test_email/test_email.py
    +++ b/Lib/test/test_email/test_email.py
    @@ -3406,6 +3406,25 @@ def test_getaddresses(self):
                [('Al Person', 'aperson@dom.ain'),
                 ('Bud Person', 'bperson@dom.ain')])
     
    +    def test_getaddresses_trailing_comma(self):
    +        alice = ('', 'alice@example.com')
    +        bob = ('', 'bob@example.com')
    +        empty = ('', '')
    +        for fields, expected in (
    +            (['alice@example.com,'], [alice]),
    +            (['alice@example.com', 'bob@example.com,'], [alice, bob]),
    +            (['alice@example.com,', 'bob@example.com'], [alice, empty, bob]),
    +            (['alice@example.com, '], [alice, empty]),
    +        ):
    +            with self.subTest(fields=fields):
    +                self.assertEqual(utils.getaddresses(fields), expected)
    +
    +        # A trailing comma must not hide a missing separator.
    +        self.assertEqual(
    +            utils.getaddresses(['alice@example.com <bob@example.com>,']),
    +            [empty],
    +        )
    +
         def test_getaddresses_comma_in_name(self):
             """GH-106669 regression test."""
             self.assertEqual(
    diff --git a/Misc/NEWS.d/next/Library/2026-12-20-18-01-24.gh-issue-164086.aQ9fK2.rst b/Misc/NEWS.d/next/Library/2026-12-20-18-01-24.gh-issue-164086.aQ9fK2.rst
    new file mode 100644
    index 000000000000000..69fba2bbcf7bcda
    --- /dev/null
    +++ b/Misc/NEWS.d/next/Library/2026-12-20-18-01-24.gh-issue-164086.aQ9fK2.rst
    @@ -0,0 +1,2 @@
    +Fix :func:`email.utils.getaddresses` rejecting a valid address list ending
    +in a comma in strict mode.
    ```

    [Full diff on GitHub](https://github.com/python/cpython/pull/164127.diff)

<!-- status:end -->

`getaddresses(["a@example.com,"])` returns `[("", "")]` in default strict mode, while the same input with `strict=False` returns `[("", "a@example.com")]`. RFC 5322's `obs-addr-list` permits a trailing comma after an address.

## The bug
Strict validation counts expected addresses as `1 + v.count(",")`, turning a trailing comma into an expected extra address; the parser returns one address, so the count mismatch makes `getaddresses` return the empty tuple. Confirmed on CPython 3.15.3.

## The model
The action parses both a plain address and the same address with a trailing comma; the invariant requires the mailbox to survive in both cases. The source is [`Lib/email/utils.py`](https://github.com/python/cpython/blob/d12b43d64556ac38dedfbebea2de99d73e624294/Lib/email/utils.py).

```python
from typing import Literal
import email.utils

input_value = "a@example.com"
addresses = [("", "a@example.com")]

def parse(value: Literal["a@example.com,", "a@example.com"]) -> None:
    global input_value, addresses
    input_value = value
    addresses = email.utils.getaddresses([value])

def trailing_comma_address_survives() -> bool:
    return addresses == [("", "a@example.com")]
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant trailing_comma_address_survives is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  input_value = 'a@example.com'
  addresses = [('', 'a@example.com')]

State 2: <parse('a@example.com,')>
  input_value = 'a@example.com,'
  addresses = [('', '')]

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Strip a trailing comma from each field before counting expected addresses. `Lib/email/utils.py`
```diff
--- a/Lib/email/utils.py
+++ b/Lib/email/utils.py
@@ -184,7 +184,9 @@
     for v in fieldvalues:
         # When a comma is used in the Real Name part it is not a deliminator.
         # So strip those out before counting the commas.
-        v = _strip_quoted_realnames(v)
+        v = _strip_quoted_realnames(v).rstrip()
+        if v.endswith(','):
+            v = v[:-1]
         # Expected number of addresses: 1 + number of commas
         n += 1 + v.count(',')
     if len(result) != n:
```

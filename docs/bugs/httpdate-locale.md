---
library: httpdate
version: 1.2.0
stars: 2
downloads: 15468
verified: 2026-12-20
fix: "+5 −1"
category: correctness
engine: python
blocked: "tla-py can't translate the method .is_valid_httpdate (line 15)"
issue: jamielinux/httpdate#12
---
# httpdate formats HTTP dates with locale-dependent weekday and month names.

<!-- status:start -->
<div class="bug-status-block" markdown>

<span class="gh-open">:octicons-issue-opened-16:</span> Issue [jamielinux/httpdate#12](https://github.com/jamielinux/httpdate/issues/12) <span class="gh-muted">· open</span>

<span class="gh-open">:octicons-git-pull-request-16:</span> Pull request [jamielinux/httpdate#13](https://github.com/jamielinux/httpdate/pull/13) <span class="gh-muted">· open · by</span> [@aryanranderiya](https://github.com/aryanranderiya) <span class="gh-muted">·</span> <span class="fix-add">+18</span> <span class="fix-del">−1</span>

</div>

??? note pr-diff "Diff of #13"

    ```diff
    diff --git a/src/httpdate/httpdate.py b/src/httpdate/httpdate.py
    index 6c9fa0b..5dd8ac8 100644
    --- a/src/httpdate/httpdate.py
    +++ b/src/httpdate/httpdate.py
    @@ -300,7 +300,11 @@ def unixtime_to_httpdate(unixtime: int) -> str:
             raise ValueError(msg) from None
     
         # IMF-fixdate format.
    -    return date.strftime("%a, %d %b %Y %H:%M:%S GMT")
    +    return (
    +        f"{WEEKDAYS[date.weekday()][1]}, {date.day:02d} "
    +        f"{list(MONTHS)[date.month - 1]} {date.year:04d} "
    +        f"{date.hour:02d}:{date.minute:02d}:{date.second:02d} GMT"
    +    )
     
     
     def is_valid_httpdate(httpdate: str) -> bool:
    diff --git a/tests/test_unixtime_to_httpdate.py b/tests/test_unixtime_to_httpdate.py
    index 62f7f45..36124ab 100644
    --- a/tests/test_unixtime_to_httpdate.py
    +++ b/tests/test_unixtime_to_httpdate.py
    @@ -1,6 +1,7 @@
     # SPDX-FileCopyrightText: Copyright © 2023 Jamie Nguyen <j@jamielinux.com>
     # SPDX-License-Identifier: MIT
     
    +import locale
     import sys
     
     import pytest
    @@ -50,3 +51,15 @@ def test_unixtime_good(value, expected):
     def test_unixtime_bad(value):
         with pytest.raises(ValueError, match="is out of range"):
             unixtime_to_httpdate(value)
    +
    +
    +def test_unixtime_locale_independent():
    +    previous = locale.setlocale(locale.LC_TIME)
    +    try:
    +        try:
    +            locale.setlocale(locale.LC_TIME, ("fr_FR", "UTF-8"))
    +        except locale.Error:
    +            pytest.skip("fr_FR.UTF-8 locale is not available")
    +        assert unixtime_to_httpdate(784111777) == "Sun, 06 Nov 1994 08:49:37 GMT"
    +    finally:
    +        locale.setlocale(locale.LC_TIME, previous)
    ```

    [Full diff on GitHub](https://github.com/jamielinux/httpdate/pull/13.diff)

<!-- status:end -->

On a machine using a French locale, formatting Unix timestamp 784111777 returns `dim., 06 nov. 1994 08:49:37 GMT`. That is not an IMF-fixdate: weekday and month names must be English, and the library's own `is_valid_httpdate` rejects the result.

## The bug
httpdate documents strict RFC 9110 Section 5.6.7 compliance and says weekday and month names must be English. `unixtime_to_httpdate` instead calls `datetime.strftime("%a, %d %b ...")`, so any non-English `LC_TIME` changes the wire format. Reproduced on httpdate 1.2.0 with `LC_TIME=fr_FR.UTF-8`.

## The model
The action formats one fixed timestamp under the French locale, and the invariant requires the result to be a valid ASCII HTTP date as judged by the library's own validator. The source is [`src/httpdate/httpdate.py`](https://github.com/jamielinux/httpdate/blob/f73d73187a15984cc1c073cd2819b9d39bb3639a/src/httpdate/httpdate.py).

```python
from typing import Literal
import locale
import httpdate

locale.setlocale(locale.LC_TIME, "fr_FR.UTF-8")
formatted = "Sun, 06 Nov 1994 08:49:37 GMT"
seen = False

def format_time(stamp: Literal[784111777]) -> None:
    global formatted, seen
    seen = True
    formatted = httpdate.unixtime_to_httpdate(stamp)

def valid_httpdate() -> bool:
    return httpdate.is_valid_httpdate(formatted) and formatted.isascii()
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant valid_httpdate is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  formatted = 'Sun, 06 Nov 1994 08:49:37 GMT'
  seen = False

State 2: <format_time(784111777)>
  formatted = 'dim., 06 nov. 1994 08:49:37 GMT'
  seen = True

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Format the date from the module's existing `WEEKDAYS` and `MONTHS` tables instead of locale-dependent `strftime`. `src/httpdate/httpdate.py`
```diff
--- a/src/httpdate/httpdate.py
+++ b/src/httpdate/httpdate.py
@@ -300,7 +300,11 @@
         raise ValueError(msg) from None
 
     # IMF-fixdate format.
-    return date.strftime("%a, %d %b %Y %H:%M:%S GMT")
+    return (
+        f"{WEEKDAYS[date.weekday()][1]}, {date.day:02d} "
+        f"{list(MONTHS)[date.month - 1]} {date.year:04d} "
+        f"{date.hour:02d}:{date.minute:02d}:{date.second:02d} GMT"
+    )
 
 
 def is_valid_httpdate(httpdate: str) -> bool:
```

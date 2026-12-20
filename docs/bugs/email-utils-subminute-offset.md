---
library: cpython
version: 3.15.3
stars: 76868
downloads: n/a (stdlib)
verified: 2026-12-20
fix: "+2 −0"
category: correctness
logo: python
engine: python
blocked: "tla-py can't translate the method .rsplit (line 18)"
issue: python/cpython#164085
---
# email.utils.format_datetime emits a six-digit zone for sub-minute UTC offsets.

<!-- status:start -->
<div class="bug-status-block" markdown>

<span class="gh-open">:octicons-issue-opened-16:</span> Issue [python/cpython#164085](https://github.com/python/cpython/issues/164085) <span class="gh-muted">· open</span>

<span class="gh-muted">:octicons-git-pull-request-16: No pull request fixes this yet</span>

</div>

<!-- status:end -->

`format_datetime(datetime(2024, 1, 2, 3, 4, 5, tzinfo=timezone(timedelta(seconds=30))))` returns `"Tue, 02 Jan 2024 03:04:05 +000030"`. RFC 2822 numeric zones are `[+-]HHMM` only, so this output is not a valid RFC 2822 date.

## The bug
`format_datetime`'s docstring says it turns a datetime into a date string as specified in RFC 2822, but `dt.strftime("%z")` returns `+HHMMSS` when the offset has seconds and the function passes it through. Confirmed on CPython 3.15.3.

## The model
The action formats offsets of zero and 30 seconds, catching a rejected value, and the invariant accepts either rejection or an exactly four-digit RFC 2822 numeric zone. The source is [`Lib/email/utils.py`](https://github.com/python/cpython/blob/d12b43d64556ac38dedfbebea2de99d73e624294/Lib/email/utils.py).

```python
from typing import Literal
from datetime import datetime, timedelta, timezone
import email.utils

result = "rejected"

def format_offset(seconds: Literal[0, 30]) -> None:
    global result
    dt = datetime(2024, 1, 2, 3, 4, 5, tzinfo=timezone(timedelta(seconds=seconds)))
    try:
        result = email.utils.format_datetime(dt)
    except ValueError:
        result = "rejected"

def rfc2822_zone_is_whole_minutes() -> bool:
    if result == "rejected":
        return True
    zone = result.rsplit(" ", 1)[-1]
    return len(zone) == 5 and zone[0] in "+-" and zone[1:].isdigit()
```

## What tla-py found
```text
Checking model.py: 1 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant rfc2822_zone_is_whole_minutes is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  result = 'rejected'

State 2: <format_offset(30)>
  result = 'Tue, 02 Jan 2024 03:04:05 +000030'

3 states generated, 3 distinct states found, 1 states left on queue.
The depth of the state graph search is 2. Finished in 0.01s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Reject offsets whose `%z` form is longer than five characters instead of emitting an invalid RFC 2822 zone. `Lib/email/utils.py`
```diff
--- a/Lib/email/utils.py
+++ b/Lib/email/utils.py
@@ -284,6 +284,8 @@
         zone = '-0000'
     else:
         zone = dt.strftime("%z")
+        if len(zone) > 5:
+            raise ValueError("RFC 2822 numeric zone offsets must be whole minutes")
     return _format_timetuple_and_zone(now, zone)
 
 
```

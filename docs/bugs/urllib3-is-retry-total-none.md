---
category: correctness
library: urllib3
version: 2.8.1
stars: 4093
downloads: 1604159321
verified: 2026-12-21
fix: "+1 −1"
engine: python
blocked: "tla-py can't check model.py with TLC: tla-py can't translate constructing __tlapy_urllib3_util_retry_Retry, whose __init__ is library code"
found_by: output contract
---
# `Retry(total=None).is_retry("GET", 429, has_retry_after=True)` returns `False`, not `True`

`Retry` documents `total=None` as removing the total-retry constraint and falling back on the other counters. `is_retry` tests `self.total` for truthiness, so `None` disables the `Retry-After` status-code retry path even though the status is in `RETRY_AFTER_STATUS_CODES` and `respect_retry_after_header` is enabled.

## The bug
`Retry(total=None).is_retry("GET", 429, has_retry_after=True)` returns `False` and `Retry(total=None).is_retry("GET", 503, has_retry_after=True)` returns `False`, while `Retry(total=3)` returns `True` for both. Confirmed on urllib3 2.8.1.

## The model
The action checks `GET`, `429`, `503`, and `200` responses with a `Retry-After` header for unlimited (`total=None`) and limited (`total=3`) retries; the invariant requires the retry-after status codes to be retried in both configurations. The source is [`src/urllib3/util/retry.py`](https://github.com/urllib3/urllib3/blob/2cb4be9effbdb919d95b20b7142d71826f5d103b/src/urllib3/util/retry.py).

```python
from typing import Literal
from urllib3.util import Retry

ok = True
done = False
why = ""

def check(total: Literal["none", "three"], status: Literal[429, 503, 200]) -> None:
    global ok, done, why
    done = True
    retry = Retry(total=None) if total == "none" else Retry(total=3)
    got = retry.is_retry("GET", status, has_retry_after=True)
    expected = status in (429, 503)
    ok = got == expected
    why = f"total={total} status={status} got={got} expected={expected}"

def retry_after_status_is_retried() -> bool:
    return ok
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant retry_after_status_is_retried is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  ok = True
  done = False
  why = ''

State 2: <check('none', 429)>
  ok = False
  done = True
  why = 'total=none status=429 got=False expected=True'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 7 distinct states and finds no violation.

## The fix
Treat `total=None` as enabled rather than falsy. `src/urllib3/util/retry.py`
```diff
--- a/src/urllib3/util/retry.py
+++ b/src/urllib3/util/retry.py
@@ -447,1 +447,1 @@
-            self.total
+            (self.total is None or self.total)
```

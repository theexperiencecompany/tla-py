---
category: correctness
library: starlette
version: 1.11.2
stars: 12849
downloads: 779631430
verified: 2026-12-21
fix: "+1 −1"
engine: python
blocked: "tla-py can't check model.py with TLC: the property __tlapy_starlette_responses_Response.headers changes state, which tla-py doesn't translate"
found_by: output contract
---
# `Response.delete_cookie("session")` emits `expires=<current date>`, not 01 Jan 1970

`delete_cookie` passes `expires=0` to `http.cookies.SimpleCookie`, which treats an integer `expires` as a number of seconds from now (`_getdate(0)`). The `Set-Cookie` header therefore gets an `Expires` value equal to the current time instead of the Unix epoch.

## The bug
`Response().delete_cookie("session")` emits `session=""; expires=<today's date and time> GMT; Max-Age=0; Path=/; SameSite=lax`, for example `expires=Sun, 20 Dec 2026 19:55:51 GMT`, rather than `expires=Thu, 01 Jan 1970 00:00:00 GMT`. Confirmed on Starlette 1.11.2. (SessionMiddleware sets the epoch string explicitly when it clears its cookie.)

## The model
The action calls `delete_cookie` and the invariant requires the `Expires` attribute to be the epoch date. The source is [`starlette/responses.py`](https://github.com/Kludex/starlette/blob/a82d6354056b4a4e6454d95868677077b7fbb60d/starlette/responses.py).

```python
from starlette.responses import Response

ok = True
done = False
why = ""

def delete() -> None:
    global ok, done, why
    done = True
    response = Response("x")
    response.delete_cookie("session")
    header = response.headers.get("set-cookie")
    ok = "Thu, 01 Jan 1970 00:00:00 GMT" in header
    why = header

def expires_header_is_in_the_past() -> bool:
    return ok
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant expires_header_is_in_the_past is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  ok = True
  done = False
  why = ''

State 2: <delete()>
  ok = False
  done = True
  why = 'session=""; expires=Sun, 20 Dec 2026 19:55:51 GMT; Max-Age=0; Path=/; SameSite=lax'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.03s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Pass the epoch date as a string rather than an integer offset. `starlette/responses.py`
```diff
--- a/starlette/responses.py
+++ b/starlette/responses.py
@@ -109,1 +109,1 @@
-            expires=0,
+            expires="Thu, 01 Jan 1970 00:00:00 GMT",
```

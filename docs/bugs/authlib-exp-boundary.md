---
category: security
library: authlib
version: 1.9.12
stars: 5484
downloads: 185350200
verified: 2026-12-21
fix: "+1 −1"
engine: python
blocked: "tla-py can't check model.py with TLC: JWTClaims subclasses dict, which tla-py doesn't translate"
found_by: output contract
---
# `JWTClaims({"exp": 100}).validate(now=100)` accepts the expired token

`JWTClaims.validate_exp` rejects a token only when `exp < now - leeway`, so a token whose `exp` equals the current time is still accepted. The class's own docstring says the token must not be accepted on or after `exp`.

## The bug
`JWTClaims({"exp": 100}, {"alg": "none"}).validate(now=100)` returns normally instead of raising `ExpiredTokenError`; with `exp=99` it raises, and with `exp=101` it passes. Confirmed on authlib 1.9.12.

## The model
The action validates tokens expiring one second before, at, and one second after `now=100`; the invariant requires `exp <= now` to be rejected. The source is [`authlib/jose/rfc7519/claims.py`](https://github.com/authlib/authlib/blob/f4a45f2bdab1a733f00578a1e3aa00771acde6db/authlib/jose/rfc7519/claims.py).

```python
from typing import Literal
from authlib.jose import JWTClaims
from authlib.jose.errors import ExpiredTokenError

ok = True
done = False
why = ""

def validate(exp: Literal[99, 100, 101]) -> None:
    global ok, done, why
    done = True
    claims = JWTClaims({"exp": exp}, {"alg": "none"})
    try:
        claims.validate(now=100)
        expired = False
    except ExpiredTokenError:
        expired = True
    ok = expired == (exp <= 100)
    why = f"exp={exp}: expired={expired}"

def token_is_expired_at_exp() -> bool:
    return ok
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant token_is_expired_at_exp is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  ok = True
  done = False
  why = ''

State 2: <validate(100)>
  ok = False
  done = True
  why = 'exp=100: expired=False'

3 states generated, 3 distinct states found, 1 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 4 distinct states and finds no violation.

## The fix
Reject tokens at the expiration boundary as well. `authlib/jose/rfc7519/claims.py`
```diff
--- a/authlib/jose/rfc7519/claims.py
+++ b/authlib/jose/rfc7519/claims.py
@@ -178 +178 @@
-            if exp < (now - leeway):
+            if exp <= (now - leeway):
```

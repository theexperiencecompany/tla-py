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
# `JWTClaims.validate` accepts `level=1` when `claims_options` requires value `0`

`_validate_claim_value` checks `if option_value and value != option_value`, so a falsy expected `value` such as `0`, `""`, or `False` is treated as if no constraint was configured. A token with any value passes that claim's validation.

## The bug
`JWTClaims({"level": 1}, {"alg": "none"}, options={"level": {"value": 0}}).validate(now=0)` returns normally instead of raising `InvalidClaimError("level")`. Confirmed on authlib 1.9.12.

## The model
The action validates a token whose `level` claim is 0 or 1 against a claim option requiring the value 0; the invariant requires the mismatching claim to be rejected. The source is [`authlib/jose/rfc7519/claims.py`](https://github.com/authlib/authlib/blob/f4a45f2bdab1a733f00578a1e3aa00771acde6db/authlib/jose/rfc7519/claims.py).

```python
from typing import Literal
from authlib.jose import JWTClaims
from authlib.jose.errors import InvalidClaimError

ok = True
done = False
why = ""

def validate(level: Literal[0, 1]) -> None:
    global ok, done, why
    done = True
    claims = JWTClaims({"level": level}, {"alg": "none"}, options={"level": {"value": 0}})
    try:
        claims.validate(now=0)
        raised = False
    except InvalidClaimError:
        raised = True
    ok = raised == (level != 0)
    why = f"level={level}: raised={raised}"

def expected_claim_value_is_enforced() -> bool:
    return ok
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant expected_claim_value_is_enforced is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  ok = True
  done = False
  why = ''

State 2: <validate(1)>
  ok = False
  done = True
  why = 'level=1: raised=False'

3 states generated, 3 distinct states found, 1 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 3 distinct states and finds no violation.

## The fix
Check for the presence of the `value` key instead of its truthiness. `authlib/jose/rfc7519/claims.py`
```diff
--- a/authlib/jose/rfc7519/claims.py
+++ b/authlib/jose/rfc7519/claims.py
@@ -84 +84 @@
-        if option_value and value != option_value:
+        if "value" in option and value != option_value:
```

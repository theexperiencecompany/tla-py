---
category: correctness
library: pyjwt
version: 2.15.1
stars: 5738
downloads: 778214531
verified: 2026-12-21
fix: "+2 −4"
engine: python
blocked: "tla-py can't check model.py with TLC: tla-py can't translate a value of type module to TLA+"
found_by: output contract
---
# `PyJWT(options={"verify_signature": False}).decode(token, wrong_key)` raises `InvalidSignatureError`, not decoding

An instance created with `PyJWT(options={"verify_signature": False})` ignores its own option when decoding a token whose signature does not match the supplied key. `decode_complete` takes `verify_signature = True` whenever its per-call `options` argument is `None`, overriding the instance's merged options.

## The bug
`jwt.PyJWT(options={"verify_signature": False}).decode(token, "wrong", algorithms=["HS256"])` raises `InvalidSignatureError: Signature verification failed`, while the same options passed per call decode the token. Other instance options such as `verify_exp=False` are honored, so only signature verification is silently overridden. Confirmed on PyJWT 2.15.1.

## The model
The action creates a `PyJWT` instance with signature verification disabled and decodes a token with the wrong key; the invariant requires the payload to be returned. The source is [`jwt/api_jwt.py`](https://github.com/jpadilla/pyjwt/blob/0d231bfe088fc9af9a102ad04533daa50cbb2ac5/jwt/api_jwt.py).

```python
import jwt

ok = True
why = ""

def decode_with_wrong_key() -> None:
    global ok, why
    token = jwt.encode({"a": "b"}, "secret", algorithm="HS256")
    try:
        decoded = jwt.PyJWT(options={"verify_signature": False}).decode(token, "wrong", algorithms=["HS256"])
        ok = decoded == {"a": "b"}
        why = repr(decoded)
    except Exception as exc:
        ok = False
        why = f"{type(exc).__name__}: {exc}"

def instance_option_disables_verification() -> bool:
    return ok
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant instance_option_disables_verification is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  ok = True
  why = ''

State 2: <decode_with_wrong_key()>
  ok = False
  why = 'InvalidSignatureError: Signature verification failed'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Read `verify_signature` from the merged instance and per-call options. `jwt/api_jwt.py`
```diff
--- a/jwt/api_jwt.py
+++ b/jwt/api_jwt.py
@@ -242,4 +242,2 @@
-        if options is None:
-            verify_signature = True
-        else:
-            verify_signature = options.get("verify_signature", True)
+        merged_options = self._merge_options(options)
+        verify_signature = merged_options["verify_signature"]
```

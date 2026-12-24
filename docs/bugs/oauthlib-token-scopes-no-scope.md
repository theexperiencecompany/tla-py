---
category: crash
library: oauthlib
version: 4.0.1
stars: 2996
downloads: 258414982
verified: 2026-12-21
fix: "+4 −4"
engine: python
blocked: "tla-py can't check model.py with TLC: in json.loads: tla-py holds a character past ASCII only when it has no case and is no letter, digit or space, not '\\ufeff' (in '\\ufeff')"
found_by: crash
---
# `parse_token_response(...).scopes` raises `TypeError` when the token omits the optional `scope`

`parse_token_response` accepts a valid token response with no `scope` parameter (the grant may equal the requested scope), leaving both scope sets `None`. The `scopes`, `old_scopes`, `missing_scopes`, and `additional_scopes` properties then call `list()` or subtract `None` and raise `TypeError`.

## The bug
`parse_token_response('{"access_token": "x", "token_type": "Bearer"}').scopes` raises `TypeError: 'NoneType' object is not iterable` instead of returning `[]`; `missing_scopes` raises `TypeError: unsupported operand type(s) for -: 'NoneType' and 'NoneType'`. Confirmed on oauthlib 4.0.1.

## The model
The action parses token responses with and without a `scope` field and reads the `scopes` property; the invariant requires a list to be returned in both cases. The source is [`oauthlib/oauth2/rfc6749/tokens.py`](https://github.com/oauthlib/oauthlib/blob/179287a5f9067aac7b1c0d71c4c5e083ccbf58f2/oauthlib/oauth2/rfc6749/tokens.py).

```python
from typing import Literal
from oauthlib.oauth2.rfc6749.parameters import parse_token_response

ok = True
done = False
why = ""

def read_scopes(scope_kind: Literal["absent", "present"]) -> None:
    global ok, done, why
    done = True
    body = '{"access_token": "x", "token_type": "Bearer"}' if scope_kind == "absent" else '{"access_token": "x", "token_type": "Bearer", "scope": "read write"}'
    token = parse_token_response(body)
    try:
        scopes = token.scopes
        ok = (scopes == []) if scope_kind == "absent" else (set(scopes) == {"read", "write"})
        why = repr(scopes)
    except Exception as exc:
        ok = False
        why = f"{type(exc).__name__}: {exc}"

def scopes_property_always_returns_a_list() -> bool:
    return ok
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant scopes_property_always_returns_a_list is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  ok = True
  done = False
  why = ''

State 2: <read_scopes('absent')>
  ok = False
  done = True
  why = "TypeError: 'NoneType' object is not iterable"

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 3 distinct states and finds no violation.

## The fix
Coalesce missing scope sets to empty collections in the scope properties. `oauthlib/oauth2/rfc6749/tokens.py`
```diff
--- a/oauthlib/oauth2/rfc6749/tokens.py
+++ b/oauthlib/oauth2/rfc6749/tokens.py
@@ -51,1 +51,1 @@
-        return list(self._old_scope)
+        return list(self._old_scope or ())
@@ -55,1 +55,1 @@
-        return list(self._new_scope)
+        return list(self._new_scope or ())
@@ -59,1 +59,1 @@
-        return list(self._old_scope - self._new_scope)
+        return list((self._old_scope or set()) - (self._new_scope or set()))
@@ -63,1 +63,1 @@
-        return list(self._new_scope - self._old_scope)
+        return list((self._new_scope or set()) - (self._old_scope or set()))
```

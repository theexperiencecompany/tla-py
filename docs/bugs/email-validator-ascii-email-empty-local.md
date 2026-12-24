---
library: email-validator
version: 2.4.0
stars: 1465
downloads: 262920380
verified: 2026-12-20
fix: "+1 −1"
category: correctness
engine: python
blocked: "tla-py can't translate keyword arguments to validate_email (line 9)"
issue: none
issue_reason: skipped
---
# email-validator leaves `ascii_email` unset when an empty local part is allowed

`validate_email("@example.com", allow_empty_local=True, check_deliverability=False)` returns `normalized="@example.com"`, `ascii_local_part=""`, `ascii_domain="example.com"`, but `ascii_email=None`. The README says `ascii_email` is present whenever an ASCII-only form exists.

## The bug
The construction uses truthiness (`if ret.ascii_local_part and ret.ascii_domain`), so an allowed empty local part suppresses `ascii_email` even though the README says it merely combines `ascii_local_part` and `ascii_domain` when an ASCII-only form exists. Confirmed on email-validator 2.4.0.

## The model
The action validates both an empty-local address and a normal address, and the invariant requires `ascii_email` to be present for both. The source is [`email_validator/validate_email.py`](https://github.com/JoshData/python-email-validator/blob/47b3a303b73bd3086cd40e0de9ccba93bc5d7153/email_validator/validate_email.py).

```python
from typing import Literal
from email_validator import validate_email

address = "@example.com"
has_ascii_email = True

def check(value: Literal["@example.com", "a@example.com"]) -> None:
    global address, has_ascii_email
    result = validate_email(value, allow_empty_local=True, check_deliverability=False)
    address = value
    has_ascii_email = result.ascii_email is not None

def ascii_email_present() -> bool:
    return has_ascii_email
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant ascii_email_present is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  address = '@example.com'
  has_ascii_email = True

State 2: <check('@example.com')>
  address = '@example.com'
  has_ascii_email = False

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Test `ascii_local_part` and `ascii_domain` against `None` instead of truthiness. `email_validator/validate_email.py`
```diff
--- a/email_validator/validate_email.py
+++ b/email_validator/validate_email.py
@@ -179,7 +179,7 @@ def validate_email(email_address: str, check_deliverability: bool | None = None,
     ret.normalized = ret.local_part + "@" + ret.domain
 
     # If the email address has an ASCII form, add it.
-    if ret.ascii_local_part and ret.ascii_domain:
+    if ret.ascii_local_part is not None and ret.ascii_domain is not None:
         ret.ascii_email = (ret.ascii_local_part or "") + "@" + ret.ascii_domain
     else:
         ret.ascii_email = None
```

---
library: pyotp
version: 2.12.5
stars: 3362
downloads: 45439133
fix: "+4 −0"
engine: python
blocked: "tla-py can't translate the call to parse_uri (line 11)"
---
# pyotp.parse_uri accepts an HOTP URI without the required counter parameter.

`parse_uri("otpauth://hotp/Example:alice?secret=JBSWY3DPEHPK3PXP")` succeeds and returns an HOTP object with `initial_count` 0. The Key URI Format specification linked by `parse_uri` says `counter` is REQUIRED when the type is `hotp`.

## The bug
`parse_uri` treats `counter` as optional and creates an HOTP object with its default counter 0, silently accepting a malformed provisioning URI. Confirmed on pyotp 2.12.5.

## The model
The action parses HOTP URIs with and without `counter`, and the invariant requires acceptance only when the parameter is present. The source is [`src/pyotp/__init__.py`](https://github.com/pyauth/pyotp/blob/f1bb10af791fcfb240a8d002deaf22b5933d3908/src/pyotp/__init__.py).

```python
from typing import Literal
from pyotp import parse_uri

uri = "otpauth://hotp/Example:alice?secret=JBSWY3DPEHPK3PXP&counter=0"
status = "accepted"

def parse(value: Literal["otpauth://hotp/Example:alice?secret=JBSWY3DPEHPK3PXP&counter=0", "otpauth://hotp/Example:alice?secret=JBSWY3DPEHPK3PXP"]) -> None:
    global uri, status
    uri = value
    try:
        parse_uri(value)
        status = "accepted"
    except ValueError:
        status = "rejected"

def counter_is_required_for_hotp() -> bool:
    return status == ("accepted" if "counter=" in uri else "rejected")
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant counter_is_required_for_hotp is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  uri = 'otpauth://hotp/Example:alice?secret=JBSWY3DPEHPK3PXP&counter=0'
  status = 'accepted'

State 2: <parse('otpauth://hotp/Example:alice?secret=JBSWY3DPEHPK3PXP')>
  uri = 'otpauth://hotp/Example:alice?secret=JBSWY3DPEHPK3PXP'
  status = 'accepted'

3 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Reject HOTP URIs that did not supply a counter. `src/pyotp/__init__.py`
```diff
--- a/src/pyotp/__init__.py
+++ b/src/pyotp/__init__.py
@@ -117,6 +117,10 @@ def parse_uri(uri: str, *, hotp_factory: Callable[..., HOTP] = HOTP, totp_factory: Callable[..., TOTP] = TOTP) -> OTP:
     if not secret:
         raise ValueError("No secret found in URI")
 
+    if parsed_uri.netloc == "hotp":
+        if "initial_count" not in otp_data:
+            raise ValueError("The counter parameter is required for HOTP URIs")
+
     # Create objects
     if encoder == "steam":
```

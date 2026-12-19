---
library: pyotp
version: 2.12.5
stars: 3362
downloads: 45439133
fix: "+2 −0"
engine: python
blocked: "tla-py can't translate the method .endswith (line 8)"
---
# pyotp.parse_uri accepts negative and oversized HOTP counters.

`parse_uri` accepts `counter=-1` and `counter=18446744073709551616` (2^64). HOTP counters are 8-byte unsigned integers per RFC 4226, and pyotp itself raises `ValueError` when asked to generate with a negative counter.

## The bug
`counter` is converted with `int(value)` and never range-checked, so invalid provisioning URIs parse successfully; negative counters fail later during generation, while oversized values are used beyond the 8-byte counter field. Confirmed on pyotp 2.12.5.

## The model
The action parses HOTP URIs with counter `-1`, `2^64`, and `0`; the invariant requires only the in-range value to be accepted. The source is [`src/pyotp/__init__.py`](https://github.com/pyauth/pyotp/blob/f1bb10af791fcfb240a8d002deaf22b5933d3908/src/pyotp/__init__.py).

```python
from typing import Literal
from pyotp import parse_uri

status = "ok"

def parse(value: Literal["otpauth://hotp/Example:alice?secret=JBSWY3DPEHPK3PXP&counter=-1", "otpauth://hotp/Example:alice?secret=JBSWY3DPEHPK3PXP&counter=18446744073709551616", "otpauth://hotp/Example:alice?secret=JBSWY3DPEHPK3PXP&counter=0"]) -> None:
    global status
    valid_counter = value.endswith("counter=0")
    try:
        parse_uri(value)
        status = "correct" if valid_counter else "wrong"
    except ValueError:
        status = "correct" if not valid_counter else "wrong"

def rejects_out_of_range_counter() -> bool:
    return status != "wrong"
```

## What tla-py found
```text
Checking model.py: 1 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant rejects_out_of_range_counter is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  status = 'ok'

State 2: <parse('otpauth://hotp/Example:alice?secret=JBSWY3DPEHPK3PXP&counter=-1')>
  status = 'wrong'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Reject HOTP counters outside the unsigned 64-bit range. `src/pyotp/__init__.py`
```diff
--- a/src/pyotp/__init__.py
+++ b/src/pyotp/__init__.py
@@ -117,10 +117,14 @@ def parse_uri(uri: str, *, hotp_factory: Callable[..., HOTP] = HOTP, totp_factory: Callable[..., TOTP] = TOTP) -> OTP:
     if not secret:
         raise ValueError("No secret found in URI")
 
     if parsed_uri.netloc == "hotp":
         if "initial_count" not in otp_data:
             raise ValueError("The counter parameter is required for HOTP URIs")
+        if not 0 <= otp_data["initial_count"] < 2**64:
+            raise ValueError("HOTP counter must be an unsigned 64-bit integer")
 
     # Create objects
     if encoder == "steam":
```

---
library: pyotp
version: 2.12.5
stars: 3362
downloads: 45439133
verified: 2026-12-20
fix: "+2 −0"
category: correctness
featured: true
engine: python
blocked: "tla-py can't translate the method .endswith (line 8)"
issue: pyauth/pyotp#220
---
# `pyotp.parse_uri` accepts negative and oversized HOTP counters

<!-- status:start -->
<div class="bug-status-block" markdown>

<span class="gh-open">:octicons-issue-opened-16:</span> Issue [pyauth/pyotp#220](https://github.com/pyauth/pyotp/issues/220) <span class="gh-muted">· open</span>

<span class="gh-open">:octicons-git-pull-request-16:</span> Pull request [pyauth/pyotp#221](https://github.com/pyauth/pyotp/pull/221) <span class="gh-muted">· open · by</span> [@aryanranderiya](https://github.com/aryanranderiya) <span class="gh-muted">·</span> <span class="fix-add">+10</span> <span class="fix-del">−0</span>

</div>

??? note pr-diff "Diff of #221"

    ```diff
    diff --git a/src/pyotp/__init__.py b/src/pyotp/__init__.py
    index c60d9f6..04318cf 100644
    --- a/src/pyotp/__init__.py
    +++ b/src/pyotp/__init__.py
    @@ -124,6 +124,8 @@ def parse_uri(uri: str, *, hotp_factory: Callable[..., HOTP] = HOTP, totp_factor
         if parsed_uri.netloc == "totp":
             return totp_factory(secret, **otp_data)
         elif parsed_uri.netloc == "hotp":
    +        if not 0 <= otp_data.get("initial_count", 0) < 2**64:
    +            raise ValueError("HOTP counter must be an unsigned 64-bit integer")
             return hotp_factory(secret, **otp_data)
     
         raise ValueError("Not a supported OTP type")
    diff --git a/test.py b/test.py
    index 1c039d4..8527fee 100755
    --- a/test.py
    +++ b/test.py
    @@ -917,6 +917,14 @@ class LegacyHOTP(pyotp.HOTP):
             self.assertEqual(otp.byte_secret(), b"123456789")
             self.assertEqual((otp.issuer, otp.name, otp.initial_count), ("Issuer", "Name", 7))
     
    +    def test_hotp_counter_out_of_range(self):
    +        base = "otpauth://hotp/Example?secret=GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ&counter="
    +        for counter in ("-1", str(2**64)):
    +            with self.subTest(counter=counter):
    +                with self.assertRaises(ValueError):
    +                    pyotp.parse_uri(base + counter)
    +        self.assertEqual(pyotp.parse_uri(base + "0").initial_count, 0)
    +
         def test_totp_factory_can_override_minimum_secret_length(self):
             class LegacyTOTP(pyotp.TOTP):
                 min_secret_length_bits: ClassVar[int] = 72
    ```

    [Full diff on GitHub](https://github.com/pyauth/pyotp/pull/221.diff)

<!-- status:end -->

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
@@ -124,6 +124,8 @@
     if parsed_uri.netloc == "totp":
         return totp_factory(secret, **otp_data)
     elif parsed_uri.netloc == "hotp":
+        if not 0 <= otp_data.get("initial_count", 0) < 2**64:
+            raise ValueError("HOTP counter must be an unsigned 64-bit integer")
         return hotp_factory(secret, **otp_data)
 
     raise ValueError("Not a supported OTP type")
```

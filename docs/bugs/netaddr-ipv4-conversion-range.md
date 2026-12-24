---
category: correctness
library: netaddr
version: 1.3.0
stars: 831
downloads: 11076572
verified: 2026-12-20
fix: "+2 −2"
engine: python
blocked: "in __tlapy_netaddr_ip_IPNetwork____init__: tla-py translates super() only with no arguments, in a method (line 1003)"
found_by: documented error contract
issue: netaddr/netaddr#429
---
# netaddr `.ipv4()` converts unmappable IPv6 values into negative addresses instead of raising `AddrConversionError`

<!-- status:start -->
<div class="bug-status-block" markdown>

<span class="gh-open">:octicons-issue-opened-16:</span> Issue [netaddr/netaddr#429](https://github.com/netaddr/netaddr/issues/429) <span class="gh-muted">· open</span>

<span class="gh-muted">:octicons-git-pull-request-16: No pull request fixes this yet</span>

</div>

<!-- status:end -->

`IPAddress("::1:0:0").ipv4()` raises `AddrFormatError: bad address format: -281466386776064`, and `IPNetwork("::1:0:0/96").ipv4()` raises `ValueError: -281466386776064 is not a valid 32-bit unsigned integer!`. Both methods document that an IPv6 value that cannot be converted raises `AddrConversionError`.

## The bug
The IPv4-mapped branch is guarded by `_ipv4.max_int <= value <= 0xFFFFFFFFFFFF` instead of starting at `0xFFFF00000000`. Any IPv6 value between `2**32` and `0xFFFF00000000 - 1` enters the mapped branch, subtracts the mapped base, and produces a negative integer that then crashes inside the IPv4 constructor. Confirmed on netaddr 1.3.0.

## The model
The action calls `.ipv4()` on an IPv6 address and network outside both the IPv4-compatible and IPv4-mapped ranges; the invariant requires an `AddrConversionError`. The source is [`netaddr/ip/__init__.py`](https://github.com/netaddr/netaddr/blob/ebfa314737a0f6c71c22e8df99bd7d5d031cf434/netaddr/ip/__init__.py).

```python
from typing import Literal
from netaddr import AddrConversionError, IPAddress, IPNetwork

checked = False
ok = True

def convert(kind: Literal["address", "network"]) -> None:
    global checked, ok
    checked = True
    try:
        if kind == "address":
            IPAddress("::1:0:0").ipv4()
        else:
            IPNetwork("::1:0:0/96").ipv4()
        ok = False
    except AddrConversionError:
        ok = True
    except Exception:
        ok = False

def rejects_with_conversion_error() -> bool:
    return not checked or ok
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant rejects_with_conversion_error is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  checked = False
  ok = True

State 2: <convert('address')>
  checked = True
  ok = False

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Start the IPv4-mapped conversion range at `0xFFFF00000000` in both `IPAddress.ipv4` and `IPNetwork.ipv4`. `netaddr/ip/__init__.py`
```diff
--- a/netaddr/ip/__init__.py
+++ b/netaddr/ip/__init__.py
@@ -572,7 +572,7 @@
         elif self._module.version == 6:
             if 0 <= self._value <= _ipv4.max_int:
                 ip = klass(self._value, 4)
-            elif _ipv4.max_int <= self._value <= 0xFFFFFFFFFFFF:
+            elif 0xFFFF00000000 <= self._value <= 0xFFFFFFFFFFFF:
                 ip = klass(self._value - 0xFFFF00000000, 4)
             else:
                 raise AddrConversionError(
@@ -1273,7 +1273,7 @@
             if 0 <= self._value <= _ipv4.max_int:
                 addr = _ipv4.int_to_str(self._value)
                 ip = klass('%s/%d' % (addr, self.prefixlen - 96))
-            elif _ipv4.max_int <= self._value <= 0xFFFFFFFFFFFF:
+            elif 0xFFFF00000000 <= self._value <= 0xFFFFFFFFFFFF:
                 addr = _ipv4.int_to_str(self._value - 0xFFFF00000000)
                 ip = klass('%s/%d' % (addr, self.prefixlen - 96))
             else:
```

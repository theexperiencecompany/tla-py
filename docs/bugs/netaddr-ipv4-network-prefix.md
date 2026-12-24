---
category: crash
library: netaddr
version: 1.3.0
stars: 831
downloads: 11076572
verified: 2026-12-20
fix: "+4 −0"
engine: python
blocked: "in __tlapy_netaddr_ip_IPNetwork____init__: tla-py translates super() only with no arguments, in a method (line 1003)"
found_by: documented error contract
issue: netaddr/netaddr#430
---
# netaddr `IPNetwork('::/0').ipv4()` subtracts 96 from the prefix and raises `AddrFormatError` for a negative prefix

<!-- status:start -->
<div class="bug-status-block" markdown>

<span class="gh-open">:octicons-issue-opened-16:</span> Issue [netaddr/netaddr#430](https://github.com/netaddr/netaddr/issues/430) <span class="gh-muted">· open</span>

<span class="gh-muted">:octicons-git-pull-request-16: No pull request fixes this yet</span>

</div>

<!-- status:end -->

`IPNetwork("::/0").ipv4()` raises `AddrFormatError: invalid IPNetwork 0.0.0.0/-96`, and `IPNetwork("::/95").ipv4()` raises `AddrFormatError: invalid IPNetwork 0.0.0.0/-1`. An IPv6 network with fewer than 96 prefix bits cannot be represented as an IPv4 network, so the method's documented result is `AddrConversionError`.

## The bug
`IPNetwork.ipv4` assumes every convertible IPv6 network has a prefix length of at least 96 and always passes `self.prefixlen - 96` to the IPv4 network constructor. Short prefixes produce negative prefix lengths that fail with an unrelated `AddrFormatError`. Confirmed on netaddr 1.3.0.

## The model
The action converts `/0`, `/95`, and `/96` IPv6 networks with `.ipv4()`; the invariant requires short prefixes to raise `AddrConversionError` and only `/96` to convert. The source is [`netaddr/ip/__init__.py`](https://github.com/netaddr/netaddr/blob/ebfa314737a0f6c71c22e8df99bd7d5d031cf434/netaddr/ip/__init__.py).

```python
from typing import Literal
from netaddr import AddrConversionError, IPNetwork

checked = False
ok = True

def convert(prefix: Literal["::/0", "::/95", "::/96"]) -> None:
    global checked, ok
    checked = True
    try:
        IPNetwork(prefix).ipv4()
        ok = prefix == "::/96"
    except AddrConversionError:
        ok = prefix != "::/96"
    except Exception:
        ok = False

def rejects_short_prefix_with_conversion_error() -> bool:
    return not checked or ok
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant rejects_short_prefix_with_conversion_error is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  checked = False
  ok = True

State 2: <convert('::/0')>
  checked = True
  ok = False

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Reject IPv6 networks shorter than a 96-bit prefix with `AddrConversionError` before subtracting 96. `netaddr/ip/__init__.py`
```diff
--- a/netaddr/ip/__init__.py
+++ b/netaddr/ip/__init__.py
@@ -1270,6 +1270,10 @@
         if self._module.version == 4:
             ip = klass('%s/%d' % (self.ip, self.prefixlen))
         elif self._module.version == 6:
+            if self.prefixlen < 96:
+                raise AddrConversionError(
+                    'IPv6 address %s unsuitable for ' 'conversion to IPv4!' % self
+                )
             if 0 <= self._value <= _ipv4.max_int:
                 addr = _ipv4.int_to_str(self._value)
                 ip = klass('%s/%d' % (addr, self.prefixlen - 96))
```

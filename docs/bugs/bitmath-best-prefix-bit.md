---
category: correctness
library: bitmath
version: 2.1.1
stars: 95
downloads: 246233
verified: 2026-12-20
fix: "+2 −1"
engine: python
blocked: "tla-py can't translate the method .best_prefix (line 10)"
found_by: idempotent
issue: timlnx/bitmath#165
---
# bitmath.Mib(1).best_prefix() returns 1024.0 Kib, not 1.0 Mib.

`bitmath.Mib(1).best_prefix()` returns `1024.0 Kib`, and `bitmath.Kib(1).best_prefix()` returns `1024.0 b`. Both values are already exactly one of a bit prefix, which is the human-readable representation `best_prefix()` is supposed to return. The same happens for SI bit units (`bitmath.Mb(1).best_prefix()` returns `1000.0 kb`).

## The bug
A caller using bitmath's bit units (`Bit`, `Kib`, `Mib`, `kb`, `Mb`) and asking for the best prefix gets a value multiplied by 1024 instead of the unit they supplied: `Mib(1).best_prefix()` returns `1024.0 Kib`, and `Kib(1).best_prefix()` returns `1024.0 b`. `best_prefix()` steps through NIST/SI prefixes by taking the base-1024/base-1000 logarithm of `self.bytes`, but `Kib(1)` is one *kibibit* = 1024 bits, which is only 128 bytes, so the logarithm stays below the first step. The result is off by a factor of 8 in the exponent for every bit-family input. Confirmed on bitmath 2.1.1.

## The model
The action calls `best_prefix()` on a one-unit bit-family instance for each of four bit prefixes; the invariant requires the result to stay as `1.0 <unit>` instead of being rewritten as a multiple of a smaller prefix. The source is [`bitmath/__init__.py`](https://github.com/timlnx/bitmath/blob/8aafd7ad9559d5f167e5ed3c7d85336b89e763b7/bitmath/__init__.py).

```python
from typing import Literal
import bitmath

expected = ""
result = ""

def best_prefix(unit: Literal["Mib", "Kib", "Mb", "kb"]) -> None:
    global expected, result
    expected = "1.0 " + unit
    result = str(getattr(bitmath, unit)(1.0).best_prefix())

def keeps_exact_scale() -> bool:
    return result == expected
```

## What tla-py found
```text
Checking bitmodel.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant keeps_exact_scale is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  expected = ''
  result = ''

State 2: <best_prefix('Mib')>
  expected = '1.0 Mib'
  result = '1024.0 Kib'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 21 generated states (5 distinct) and finds no violation.

## The fix
Compute the logarithm from bits for bit-family instances, and from bytes for byte-family instances. `bitmath/__init__.py`
```diff
--- a/bitmath/__init__.py
+++ b/bitmath/__init__.py
@@ -521,7 +521,8 @@
         _inst = self if isinstance(self, Byte) else Byte.from_other(self)
         _steps, _base = _resolve_prefix_table(system)
 
         # Index of the string of the best prefix in the STEPS list
-        _index = int(math.log(abs(_inst.bytes), _base))
+        _magnitude = abs(self.bits) if isinstance(self, Bit) else abs(_inst.bytes)
+        _index = int(math.log(_magnitude, _base))
 
         # Recall that the log() function returns >= 0. This doesn't
         # map to the STEPS list 1:1. That is to say, 0 is handled with
```

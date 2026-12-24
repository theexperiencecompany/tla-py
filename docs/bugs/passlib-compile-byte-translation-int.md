---
category: crash
library: passlib
version: 1.9.6
stars: 49
downloads: 31474089
verified: 2026-12-21
fix: "+2 −0"
engine: python
blocked: "tla-py can't check model.py with TLC: tla-py can't translate the method .translate (line 14)"
found_by: crash
---
# `compile_byte_translation({65: 66})` raises `AssertionError`, not a translation table

`compile_byte_translation` documents a mapping from an input byte (`str` or `int`) to an output byte (`str` or `int`), but its implementation asserts that the value after string encoding is `bytes`. An integer output such as `66` therefore raises `AssertionError` instead of producing the translation table.

## The bug
`passlib.utils.binary.compile_byte_translation({65: 66})` raises a bare `AssertionError`, while `{65: "B"}` and `{65: b"B"}` work and the docstring/type annotation accept `int -> int`. Confirmed on passlib 1.9.6.

## The model
The action calls `compile_byte_translation` with integer, string and bytes output values and translates `"ABC"`; the invariant requires all three documented mapping forms to work. The source is [`passlib/utils/binary.py`](https://github.com/notypecheck/passlib/blob/fccb47a640cc40bc3b5e876cbbdd5552d9b15d1b/passlib/utils/binary.py).

```python
from typing import Literal
from passlib.utils.binary import compile_byte_translation

ok = True
done = False
why = ""

def translate(value_kind: Literal["int", "str", "bytes"]) -> None:
    global ok, done, why
    done = True
    value = {"int": 66, "str": "B", "bytes": b"B"}[value_kind]
    try:
        table = compile_byte_translation({65: value})
        ok = bytes(b"ABC").translate(table) == b"BBC"
        why = repr(bytes(b"ABC").translate(table))
    except Exception as exc:
        ok = False
        why = f"{type(exc).__name__}: {exc}"

def documented_mapping_forms_work() -> bool:
    return ok
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant documented_mapping_forms_work is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  ok = True
  done = False
  why = ''

State 2: <translate('int')>
  ok = False
  done = True
  why = 'AssertionError: '

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.16s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Convert an integer output byte to a one-byte `bytes` value. `passlib/utils/binary.py`
```diff
--- a/passlib/utils/binary.py
+++ b/passlib/utils/binary.py
@@ -137,3 +137,5 @@
         if isinstance(v, str):
             v = v.encode("ascii")
+        elif isinstance(v, int):
+            v = bytes([v])
         assert isinstance(v, bytes)
```

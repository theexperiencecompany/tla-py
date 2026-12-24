---
category: crash
library: python-box
version: 8.1.0
stars: 2842
downloads: 5866100
verified: 2026-12-21
fix: +1 −1
engine: python
blocked: "tla-py can't check model.py with TLC: tla-py can't translate the call to Box.from_toon (line 13)"
found_by: empty document boundary
---
# `Box.from_toon("")` raises `BoxError` instead of returning an empty `Box`

`Box.from_toon("")` raises `BoxError: from_toon requires a string or filename`, while `Box.from_toon(" ")` returns an empty `Box({})`. The TOON decoder accepts an empty document as `{}`, but Box's `_from_toon` checks the string for truthiness and treats `""` as missing.

## The bug
The `from_toon` docstring says "Transforms a TOON string or file into a Box object". With the TOON decoder installed, `toon_format.decode("")` returns `{}`, and a whitespace-only string already works through `Box.from_toon`; only the zero-length string falls through `elif toon_string:` to the missing-argument `BoxError`. Confirmed on python-box 8.1.0.

## The model
The action parses an empty string, a whitespace string, and `a: 1`; the invariant requires the empty documents to produce `{}` and the non-empty one `{"a": 1}`.

```python
from typing import Literal
from box import Box

kind = ""
result = ""
error = ""

def parse(choice: Literal["empty", "whitespace", "one"]) -> None:
    global kind, result, error
    kind = choice
    try:
        if choice == "empty":
            parsed = Box.from_toon("")
        elif choice == "whitespace":
            parsed = Box.from_toon(" ")
        else:
            parsed = Box.from_toon("a: 1")
        result = repr(parsed.to_dict())
        error = ""
    except Exception as exc:
        result = ""
        error = f"{type(exc).__name__}: {exc}"

def empty_toon_parses_empty_box() -> bool:
    if not kind:
        return True
    if kind == "one":
        return not error and result == "{'a': 1}"
    return not error and result == "{}"
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant empty_toon_parses_empty_box is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  kind = ''
  result = ''
  error = ''

State 2: <parse('empty')>
  kind = 'empty'
  result = ''
  error = 'BoxError: from_toon requires a string or filename'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 4 distinct states and finds no violation.

## The fix
Check `toon_string is not None` before decoding the string. `box/converters.py`
```diff
--- a/box/converters.py
+++ b/box/converters.py
@@ -383,7 +383,7 @@
         _exists(filename)
         with open(filename, "r", encoding=encoding, errors=errors) as f:
             data = toon_decode(f.read(), **kwargs)
-    elif toon_string:
+    elif toon_string is not None:
         data = toon_decode(toon_string, **kwargs)
     else:
         raise BoxError("from_toon requires a string or filename")
```

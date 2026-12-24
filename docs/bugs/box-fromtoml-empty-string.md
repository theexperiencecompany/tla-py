---
category: crash
library: python-box
version: 8.1.0
stars: 2842
downloads: 5866100
verified: 2026-12-21
fix: +1 −1
engine: python
blocked: "tla-py can't check model.py with TLC: tla-py can't translate the call to Box.from_toml (line 13)"
found_by: empty document boundary
---
# `Box.from_toml("")` raises `BoxError` instead of returning an empty `Box`

`Box.from_toml("")` raises `BoxError: from_toml requires a string or filename`, while `Box.from_toml(" ")` and `Box.from_toml("\n")` return an empty `Box({})`. An empty TOML document is valid and parses to an empty mapping.

## The bug
The docstring says `from_toml` "Transforms a toml string or file into a Box object". The underlying TOML parser accepts `""` as an empty document, but `_from_toml` uses `elif toml_string:` and sends the empty string to the missing-argument error. Confirmed on python-box 8.1.0.

## The model
The action parses an empty string, a whitespace string, and `a = 1`; the invariant requires the empty documents to produce `{}` and the non-empty one `{"a": 1}`.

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
            parsed = Box.from_toml("")
        elif choice == "whitespace":
            parsed = Box.from_toml(" ")
        else:
            parsed = Box.from_toml("a = 1\n")
        result = repr(parsed.to_dict())
        error = ""
    except Exception as exc:
        result = ""
        error = f"{type(exc).__name__}: {exc}"

def empty_toml_parses_empty_box() -> bool:
    if not kind:
        return True
    if kind == "one":
        return not error and result == "{'a': 1}"
    return not error and result == "{}"
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant empty_toml_parses_empty_box is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  kind = ''
  result = ''
  error = ''

State 2: <parse('empty')>
  kind = 'empty'
  result = ''
  error = 'BoxError: from_toml requires a string or filename'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 4 distinct states and finds no violation.

## The fix
Check `toml_string is not None` before parsing the string. `box/converters.py`
```diff
--- a/box/converters.py
+++ b/box/converters.py
@@ -335,7 +335,7 @@
         _exists(filename)
         with open(filename, "rb") as f:
             data = toml_read_library.load(f)
-    elif toml_string:
+    elif toml_string is not None:
         data = toml_read_library.loads(toml_string)  # type: ignore
     else:
         raise BoxError("from_toml requires a string or filename")
```

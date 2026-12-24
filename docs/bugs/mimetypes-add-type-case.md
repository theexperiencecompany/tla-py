---
category: correctness
library: cpython
version: 3.15.2
stars: 76870
downloads: n/a (stdlib)
verified: 2026-12-20
fix: "+2 −0"
engine: python
blocked: "in mimetypes.init: it changes a module global"
found_by: round trip
issue: none
issue_reason: skipped
---
# `mimetypes.add_type` accepts uppercase types and extensions that `guess_type` and `guess_extension` can never find

`MimeTypes().add_type("Application/X-Custom", ".xyz")` registers a type that `guess_type("file.xyz")` reports as `"Application/X-Custom"`, while `guess_extension("application/x-custom")` returns `None`. Likewise `add_type("application/x-custom", ".XYZ")` makes `guess_type("file.xyz")` return `None`. Both lookups lowercase their input, but `add_type` stores what it was given.

## The bug
`guess_type` lowercases the file extension and `guess_extension`/`guess_all_extensions` lowercase the MIME type, while `add_type` inserts the type and extension into the maps without normalizing their case. A mapping added with an uppercase type or extension is therefore unreachable through the matching lookup. Confirmed on CPython 3.15.2.

## The model
The action registers a lowercase, mixed-case-type, and uppercase-extension mapping, then checks both directions of the lookup; the invariant requires the added type and its extension to round-trip. The source is [`Lib/mimetypes.py`](https://github.com/python/cpython/blob/f9c9b79e0aacd850a0b1e1d9e4ca3e9d755a36ab/Lib/mimetypes.py).

```python
from typing import Literal
from mimetypes import MimeTypes

checked = False
type_found = True
extension_found = True

def check(variant: Literal["lower", "upper_type", "upper_ext"]) -> None:
    global checked, type_found, extension_found
    checked = True
    types = MimeTypes()
    if variant == "upper_type":
        types.add_type("Application/X-Custom", ".xyz")
    elif variant == "upper_ext":
        types.add_type("application/x-custom", ".XYZ")
    else:
        types.add_type("application/x-custom", ".xyz")
    type_found = types.guess_type("file.xyz")[0] == "application/x-custom"
    extension_found = types.guess_extension("application/x-custom") == ".xyz"

def added_type_roundtrips() -> bool:
    return not checked or (type_found and extension_found)
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant added_type_roundtrips is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  checked = False
  type_found = True
  extension_found = True

State 2: <check('upper_type')>
  checked = True
  type_found = False
  extension_found = False

3 states generated, 3 distinct states found, 1 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Lowercase the type and extension before storing them in the forward and inverse maps. `Lib/mimetypes.py`
```diff
--- a/Lib/mimetypes.py
+++ b/Lib/mimetypes.py
@@ -112,6 +112,8 @@
 
         if not type:
             return
+        type = type.lower()
+        ext = ext.lower()
         self.types_map[strict][ext] = type
         exts = self.types_map_inv[strict].setdefault(type, [])
         if ext not in exts:
```

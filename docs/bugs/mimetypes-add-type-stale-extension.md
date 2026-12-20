---
category: correctness
library: cpython
version: 3.15.2
stars: 76870
downloads: n/a (stdlib)
verified: 2026-12-20
fix: "+5 −0"
engine: python
blocked: "in mimetypes.init: it changes a module global"
found_by: documented inverse
issue: python/cpython#164133
---
# mimetypes.guess_extension still returns .txt for text/plain after .txt is remapped to another type.

<!-- status:start -->
<div class="bug-status-block" markdown>

<span class="gh-open">:octicons-issue-opened-16:</span> Issue [python/cpython#164133](https://github.com/python/cpython/issues/164133) <span class="gh-muted">· open</span>

<span class="gh-muted">:octicons-git-pull-request-16: No pull request fixes this yet</span>

</div>

<!-- status:end -->

After `MimeTypes.add_type("application/x-custom", ".txt")`, `guess_type("file.txt")` returns `("application/x-custom", None)`, but `guess_extension("text/plain")` still returns `".txt"`. `guess_extension`'s own docstring says the extension it returns "would be mapped to the MIME type 'type' by guess_type()"; here it maps to a different type.

## The bug
`add_type` replaces `types_map[strict][ext]` but only appends the extension to the new type's inverse list, never removing it from the old type's inverse list. `guess_extension` reads that stale inverse map, so it still suggests `.txt` for `text/plain`. Confirmed on CPython 3.15.2's `mimetypes.MimeTypes`.

## The model
The action remaps `.txt` to a custom type and asks for an extension for `text/plain` and for the custom type; the invariant requires the guessed extension to resolve back to the same MIME type. The source is [`Lib/mimetypes.py`](https://github.com/python/cpython/blob/f9c9b79e0aacd850a0b1e1d9e4ca3e9d755a36ab/Lib/mimetypes.py).

```python
from typing import Literal
from mimetypes import MimeTypes

mime = "text/plain"
extension = ".txt"
actual = "text/plain"

def guess(kind: Literal["text/plain", "application/x-custom"]) -> None:
    global mime, extension, actual
    types = MimeTypes()
    types.add_type("application/x-custom", ".txt")
    mime = kind
    extension = types.guess_extension(kind)
    actual = types.guess_type("file" + extension)[0]

def extension_matches_type() -> bool:
    return actual == mime
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant extension_matches_type is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  mime = 'text/plain'
  extension = '.txt'
  actual = 'text/plain'

State 2: <guess('text/plain')>
  mime = 'text/plain'
  extension = '.txt'
  actual = 'application/x-custom'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.01s.
```
After the fix, the same model checks all 3 distinct states and finds no violation.

## The fix
Remove the extension from the previous type's inverse list when `add_type` replaces it. `Lib/mimetypes.py`
```diff
--- a/Lib/mimetypes.py
+++ b/Lib/mimetypes.py
@@ -112,6 +112,11 @@
 
         if not type:
             return
+        old_type = self.types_map[strict].get(ext)
+        if old_type is not None and old_type != type:
+            old_exts = self.types_map_inv[strict].get(old_type)
+            if old_exts and ext in old_exts:
+                old_exts.remove(ext)
         self.types_map[strict][ext] = type
         exts = self.types_map_inv[strict].setdefault(type, [])
         if ext not in exts:
```

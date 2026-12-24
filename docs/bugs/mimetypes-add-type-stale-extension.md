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
# `mimetypes.guess_extension` still returns `.txt` for `text/plain` after `.txt` is remapped to another type

<!-- status:start -->
<div class="bug-status-block" markdown>

<span class="gh-open">:octicons-issue-opened-16:</span> Issue [python/cpython#164133](https://github.com/python/cpython/issues/164133) <span class="gh-muted">· open</span>

<span class="gh-open">:octicons-git-pull-request-16:</span> Pull request [python/cpython#164137](https://github.com/python/cpython/pull/164137) <span class="gh-muted">· open · by</span> [@aryanranderiya](https://github.com/aryanranderiya) <span class="gh-muted">·</span> <span class="fix-add">+16</span> <span class="fix-del">−0</span>

</div>

??? note pr-diff "Diff of #164137"

    ```diff
    diff --git a/Lib/mimetypes.py b/Lib/mimetypes.py
    index d5d892f870869d..9f34f0a81142db 100644
    --- a/Lib/mimetypes.py
    +++ b/Lib/mimetypes.py
    @@ -114,6 +114,11 @@ def add_type(self, type, ext, strict=True):
     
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
    diff --git a/Lib/test/test_mimetypes.py b/Lib/test/test_mimetypes.py
    index 20435a5d7e89c6..d27986e303da02 100644
    --- a/Lib/test/test_mimetypes.py
    +++ b/Lib/test/test_mimetypes.py
    @@ -376,6 +376,13 @@ def test_added_types_case_sensitive_preferred(self):
                 ("text/x-test-lowercase-non-strict", None),
             )
     
    +    def test_add_type_replaces_extension(self):
    +        self.db.add_type("application/x-custom", ".txt")
    +        self.assertEqual(self.db.guess_extension("application/x-custom"), ".txt")
    +        ext = self.db.guess_extension("text/plain")
    +        self.assertNotEqual(ext, ".txt")
    +        self.assertEqual(self.db.guess_file_type(f"file{ext}")[0], "text/plain")
    +
         def test_default_data(self):
             eq = self.assertEqual
             eq(self.db.guess_file_type("foo.html"), ("text/html", None))
    diff --git a/Misc/NEWS.d/next/Library/2026-12-21-02-54-11.gh-issue-164133.-FU_I8.rst b/Misc/NEWS.d/next/Library/2026-12-21-02-54-11.gh-issue-164133.-FU_I8.rst
    new file mode 100644
    index 00000000000000..c7a96a13ebab62
    --- /dev/null
    +++ b/Misc/NEWS.d/next/Library/2026-12-21-02-54-11.gh-issue-164133.-FU_I8.rst
    @@ -0,0 +1,4 @@
    +Fix :meth:`mimetypes.MimeTypes.add_type` to remove a replaced extension from
    +the previous type's list of extensions, so
    +:meth:`mimetypes.MimeTypes.guess_extension` no longer returns an extension
    +that maps to another type.
    ```

    [Full diff on GitHub](https://github.com/python/cpython/pull/164137.diff)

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

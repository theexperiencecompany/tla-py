---
category: correctness
library: python-multipart
version: 0.0.37
stars: 543
downloads: 570797394
verified: 2026-12-21
fix: "+1 −1"
engine: tlc
blocked: none
found_by: output contract
---
# parse_options_header('form-data; filename="\\\\server\\share\\file.txt"') returns `\server\share\file.txt`, not `file.txt`

`parse_options_header` strips a Windows full path from `filename` only after unescaping quoted backslashes. Unescaping turns the leading UNC `\\` into a single `\`, so the `val[:2] == "\\\\"` check never matches and the UNC path is returned with its directory components.

## The bug
A multipart header with a UNC filename `filename="\\server\share\file.txt"` yields `{b'filename': b'\\server\\share\\file.txt'}` instead of `b'file.txt'`, while a drive path `filename="C:\Users\alice\file.txt"` is correctly reduced to `b'file.txt'`. The code comment says it handles the full-file-path IE bug. Confirmed on python-multipart 0.0.37.

## The model
The action parses a drive path and a UNC path; the invariant requires both filenames to be reduced to `file.txt`. The source is [`python_multipart/multipart.py`](https://github.com/Kludex/python-multipart/blob/ccae070e8b9cf2aeaa19c2c5f7b8ff1c8ffe3d66/python_multipart/multipart.py).

```python
from typing import Literal
from python_multipart.multipart import parse_options_header

ok = True
done = False
why = ""

def parse(path_kind: Literal["drive", "unc"]) -> None:
    global ok, done, why
    done = True
    header = {
        "drive": r'form-data; filename="C:\Users\alice\file.txt"',
        "unc": r'form-data; filename="\\server\share\file.txt"',
    }[path_kind]
    _, options = parse_options_header(header)
    value = options[b"filename"]
    ok = value == b"file.txt"
    why = repr(value)

def full_path_is_reduced_to_basename() -> bool:
    return ok
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant full_path_is_reduced_to_basename is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  ok = True
  done = False
  why = ''

State 2: <parse('unc')>
  ok = False
  done = True
  why = "b'\\\\server\\\\share\\\\file.txt'"

3 states generated, 3 distinct states found, 1 states left on queue.
The depth of the state graph search is 2. Finished in 9.27s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Treat a single leading backslash (the post-unescape UNC form) as a full path too. `python_multipart/multipart.py`
```diff
--- a/python_multipart/multipart.py
+++ b/python_multipart/multipart.py
@@ -254 +254 @@
-        if key == "filename" and (val[1:3] == ":\\" or val[:2] == "\\\\"):
+        if key == "filename" and (val[1:3] == ":\\" or val[:2] == "\\\\" or val[:1] == "\\"):
```

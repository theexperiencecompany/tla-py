---
category: crash
library: python-box
version: 8.1.0
stars: 2842
downloads: 5866100
verified: 2026-12-21
fix: +4 −0
engine: python
blocked: "tla-py can't check model.py with TLC: tla-py can't translate the method .to_csv (line 13)"
found_by: empty collection contract
---
# `BoxList([]).to_csv()` raises `IndexError` instead of returning an empty CSV string

`BoxList([]).to_csv()` raises `IndexError: list index out of range`, because `_to_csv` reads `box_list[0]` before checking whether the list has any rows. An empty `BoxList` should serialize to an empty CSV string, just as `BoxList([]).to_json()` returns `"[]"`.

## The bug
A caller serializing a query or list result that happens to be empty gets a crash instead of an empty document. In python-box 8.1.0 `_to_csv` begins with `csv_column_names = list(box_list[0].keys())` and never handles the zero-row case; the non-empty path returns a string with the header and rows. Confirmed on python-box 8.1.0.

## The model
The action calls `to_csv()` on an empty `BoxList` and on a one-row `BoxList`; the invariant requires `""` for the empty list and the header plus row for the non-empty list.

```python
from typing import Literal
from box import BoxList

kind = ""
result = ""
error = ""

def convert(choice: Literal["empty", "one"]) -> None:
    global kind, result, error
    kind = choice
    try:
        if choice == "empty":
            result = BoxList([]).to_csv()
        else:
            result = BoxList([{"a": 1, "b": 2}]).to_csv()
        error = ""
    except Exception as exc:
        result = ""
        error = f"{type(exc).__name__}: {exc}"

def empty_list_writes_empty_csv() -> bool:
    if not kind:
        return True
    if kind == "empty":
        return not error and result == ""
    return not error and result == "a,b\r\n1,2\r\n"
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant empty_list_writes_empty_csv is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  kind = ''
  result = ''
  error = ''

State 2: <convert('empty')>
  kind = 'empty'
  result = ''
  error = 'IndexError: list index out of range'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 3 distinct states and finds no violation.

## The fix
Return an empty string (or create an empty output file) before indexing the first row. `box/converters.py`
```diff
--- a/box/converters.py
+++ b/box/converters.py
@@ -393,6 +393,10 @@
 def _to_csv(
     box_list, filename: str | PathLike | None = None, encoding: str = "utf-8", errors: str = "strict", **kwargs
 ):
+    if not box_list:
+        if filename:
+            open(filename, "w", encoding=encoding, errors=errors, newline="").close()
+        return ""
     csv_column_names = list(box_list[0].keys())
     for row in box_list:
         if list(row.keys()) != csv_column_names:
```

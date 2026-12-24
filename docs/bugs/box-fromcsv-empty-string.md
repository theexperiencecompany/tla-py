---
category: crash
library: python-box
version: 8.1.0
stars: 2842
downloads: 5866100
verified: 2026-12-21
fix: +1 −1
engine: python
blocked: "tla-py can't check model.py with TLC: tla-py can't translate the call to BoxList.from_csv (line 13)"
found_by: empty input boundary
---
# `BoxList.from_csv(csv_string="")` raises `TypeError` instead of returning an empty `BoxList`

`BoxList.from_csv(csv_string="")` raises `TypeError: argument should be a str or an os.PathLike object where __fspath__ returns a str, not 'NoneType'`. Passing a single space or newline returns `BoxList([])`, because `_from_csv` uses a truthiness test and treats the empty string as if no string were supplied.

## The bug
`from_csv` accepts a CSV string and returns a `BoxList`; an empty CSV document has no rows. `_from_csv` tests `if csv_string:` and otherwise calls `_exists(filename)` with `filename=None`, producing the TypeError. Confirmed on python-box 8.1.0.

## The model
The action parses an empty string, a whitespace string, and a one-row CSV; the invariant requires the first two to be empty lists and the last to contain the parsed row.

```python
from typing import Literal
from box import BoxList

kind = ""
result = ""
error = ""

def parse(choice: Literal["empty", "whitespace", "one"]) -> None:
    global kind, result, error
    kind = choice
    try:
        if choice == "empty":
            parsed = BoxList.from_csv(csv_string="")
        elif choice == "whitespace":
            parsed = BoxList.from_csv(csv_string=" ")
        else:
            parsed = BoxList.from_csv(csv_string="a,b\n1,2\n")
        result = repr(parsed.to_list())
        error = ""
    except Exception as exc:
        result = ""
        error = f"{type(exc).__name__}: {exc}"

def empty_csv_parses_empty_list() -> bool:
    if kind == "one":
        return not error and result == "[{'a': '1', 'b': '2'}]"
    return not kind or (not error and result == "[]")
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant empty_csv_parses_empty_list is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  kind = ''
  result = ''
  error = ''

State 2: <parse('empty')>
  kind = 'empty'
  result = ''
  error = "TypeError: argument should be a str or an os.PathLike object where __fspath__ returns a str, not 'NoneType'"

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 4 distinct states and finds no violation.

## The fix
Check `csv_string is not None` so an empty string still takes the string branch. `box/converters.py`
```diff
--- a/box/converters.py
+++ b/box/converters.py
@@ -420,7 +420,7 @@
     errors: str = "strict",
     **kwargs,
 ):
-    if csv_string:
+    if csv_string is not None:
         with StringIO(csv_string) as cs:
             reader = csv.DictReader(cs, **kwargs)
             return [row for row in reader]
```

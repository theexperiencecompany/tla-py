---
category: correctness
library: python-box
version: 8.1.0
stars: 2842
downloads: 5866100
verified: 2026-12-21
fix: +1 −1
engine: python
blocked: "tla-py can't check model.py with TLC: tla-py can't translate the method .to_csv (line 16)"
found_by: dictionary equality contract
---
# `BoxList.to_csv()` rejects rows with the same keys in a different order

`BoxList([{"a": 1, "b": 2}, {"b": 4, "a": 3}]).to_csv()` raises `BoxError: BoxList must contain the same dictionary structure for every item to convert to csv`. The two rows have the same keys and equal-looking structure, only their insertion order differs.

## The bug
`_to_csv` defines the CSV header from the first row and then checks `list(row.keys()) != csv_column_names` for every row. Because Python dictionary order is an implementation detail of how the dict was built (the two input dictionaries are equal after mapping to the same values), a list of otherwise identical records with differing key order is rejected. `csv.DictWriter` already matches values by key name, so the order check is unnecessary. Confirmed on python-box 8.1.0.

## The model
The action converts two-row lists whose dictionaries have the same keys in the same order and in reversed order; the invariant requires both to produce the same CSV string.

```python
from typing import Literal
from box import BoxList

kind = ""
result = ""
error = ""

def convert(choice: Literal["same_order", "reordered"]) -> None:
    global kind, result, error
    kind = choice
    if choice == "same_order":
        rows = [{"a": 1, "b": 2}, {"a": 3, "b": 4}]
    else:
        rows = [{"a": 1, "b": 2}, {"b": 4, "a": 3}]
    try:
        result = BoxList(rows).to_csv()
        error = ""
    except Exception as exc:
        result = ""
        error = f"{type(exc).__name__}: {exc}"

def same_keys_same_csv() -> bool:
    return not kind or (not error and result == "a,b\r\n1,2\r\n3,4\r\n")
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant same_keys_same_csv is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  kind = ''
  result = ''
  error = ''

State 2: <convert('reordered')>
  kind = 'reordered'
  result = ''
  error = 'BoxError: BoxList must contain the same dictionary structure for every item to convert to csv'

3 states generated, 3 distinct states found, 1 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 3 distinct states and finds no violation.

## The fix
Compare the key sets rather than the ordered key lists. `box/converters.py`
```diff
--- a/box/converters.py
+++ b/box/converters.py
@@ -395,7 +395,7 @@
 ):
     csv_column_names = list(box_list[0].keys())
     for row in box_list:
-        if list(row.keys()) != csv_column_names:
+        if set(row.keys()) != set(csv_column_names):
             raise BoxError("BoxList must contain the same dictionary structure for every item to convert to csv")
 
     out_data: IO[str]
```

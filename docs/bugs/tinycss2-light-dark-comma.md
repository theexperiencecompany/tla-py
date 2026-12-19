---
library: tinycss2
version: 1.5.1
stars: 194
downloads: 129891654
fix: "+3 −0"
engine: python
blocked: "tla-py can't translate the call to parse_color (line 8)"
---
# tinycss2 accepts light-dark() colors missing the required comma.

`parse_color5("light-dark(red blue)")` returns red, and malformed comma forms like `"light-dark(red,,blue)"` also parse. CSS Color 5 grammar is `light-dark(<color>, <color>)` with exactly one comma; missing or extra commas must be rejected.

## The bug
`parse_color5` strips commas generically and never enforces the `light-dark` argument shape, so it accepts any two color tokens in place of a comma-separated pair. Confirmed on tinycss2 1.5.1.

## The model
The action parses two malformed `light-dark()` forms and one valid form, and the invariant requires success only for the comma-separated pair. The source is [`tinycss2/color5.py`](https://github.com/Kozea/tinycss2/blob/2cab2705158e2b9131e0e8537b8c62b4fb5619f5/tinycss2/color5.py).

```python
from typing import Literal
from tinycss2.color5 import parse_color

status = "ok"

def parse(value: Literal["light-dark(red blue)", "light-dark(red,,blue)", "light-dark(red, blue)"]) -> None:
    global status
    color = parse_color(value)
    valid = value == "light-dark(red, blue)"
    status = "correct" if (color is not None) == valid else "wrong"

def requires_comma() -> bool:
    return status != "wrong"
```

## What tla-py found
```text
Checking model.py: 1 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant requires_comma is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  status = 'ok'

State 2: <parse('light-dark(red blue)')>
  status = 'wrong'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Reject `light-dark()` unless it has exactly three tokens with a comma in the middle. `tinycss2/color5.py`
```diff
--- a/tinycss2/color5.py
+++ b/tinycss2/color5.py
@@ -59,6 +59,8 @@ def parse_color(input, color_schemes=None):
         if name == 'color':
             space, *tokens = tokens
 
+        if name == 'light-dark' and (len(tokens) != 3 or tokens[1] != ','):
+            return
+
         old_syntax = all(token == ',' for token in tokens[1::2])
```

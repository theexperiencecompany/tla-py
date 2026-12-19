---
library: tinycss2
version: 1.5.1
stars: 194
downloads: 129891654
fix: "+2 −0"
engine: python
blocked: "tla-py can't translate keyword arguments to parse_color (line 8)"
---
# tinycss2.parse_color ignores a string color scheme other than normal.

`parse_color5("light-dark(red, blue)", color_schemes="dark")` returns red instead of blue. The docstring accepts a string or iterable for `color_schemes`, and `"dark"` is a valid scheme.

## The bug
`parse_color5` special-cases only the string `"normal"`; any other string is iterated character by character, finds no scheme named `d`, `a`, `r` or `k`, and falls back to light. Confirmed on tinycss2 1.5.1.

## The model
The action parses `light-dark(red, blue)` with string scheme `dark` and `light`, and the invariant requires the selected color to match the scheme. The source is [`tinycss2/color5.py`](https://github.com/Kozea/tinycss2/blob/2cab2705158e2b9131e0e8537b8c62b4fb5619f5/tinycss2/color5.py).

```python
from typing import Literal
from tinycss2.color5 import parse_color

status = "ok"

def choose(scheme: Literal["dark", "light"]) -> None:
    global status
    color = parse_color("light-dark(red, blue)", color_schemes=scheme)
    expected = (0.0, 0.0, 1.0) if scheme == "dark" else (1.0, 0.0, 0.0)
    status = "correct" if tuple(color.coordinates) == expected else "wrong"

def honors_string_scheme() -> bool:
    return status != "wrong"
```

## What tla-py found
```text
Checking model.py: 1 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant honors_string_scheme is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  status = 'ok'

State 2: <choose('dark')>
  status = 'wrong'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Handle any string in `COLOR_SCHEMES` before iterating an iterable of schemes. `tinycss2/color5.py`
```diff
--- a/tinycss2/color5.py
+++ b/tinycss2/color5.py
@@ -38,6 +38,8 @@ def parse_color(input, color_schemes=None):
 
     if color_schemes is None or color_schemes == 'normal':
         color_scheme = 'light'
+    elif isinstance(color_schemes, str):
+        color_scheme = color_schemes if color_schemes in COLOR_SCHEMES else 'light'
     else:
         for color_scheme in color_schemes:
             if color_scheme in COLOR_SCHEMES:
```

---
category: correctness
library: werkzeug
version: 3.1.9
stars: 6892
downloads: 229673619
verified: 2026-12-20
fix: "+1 −1"
engine: python
blocked: "in werkzeug.http.quote_header_value: tla-py can't translate the method .issuperset (line 166)"
found_by: round trip
issue: none
issue_reason: skipped
---
# `parse_options_header` discards parameters when the primary header value is empty

`dump_options_header("", {"a": "a"})` returns `"; a=a"`, but `parse_options_header("; a=a")` returns `("", {})`, losing the parameter `a`. `dump_options_header` and `parse_options_header` document themselves as reverses of each other.

## The bug
`parse_options_header` returns early when the primary value is empty (`if not value or not rest`), discarding all parameters after the semicolon. An empty primary value is valid output for `dump_options_header`, so the documented round trip loses options. Confirmed on werkzeug 3.1.9.

## The model
The action serializes and parses headers with non-empty and empty primary values; the invariant requires the option to survive the round trip. The source is [`src/werkzeug/http.py`](https://github.com/pallets/werkzeug/blob/0f43c6ebd426039e4b99ec22535c2c8a2ec2f69f/src/werkzeug/http.py).

```python
from typing import Literal
from werkzeug.http import dump_options_header, parse_options_header

header = "text/html"
option_present = True

def roundtrip(value: Literal["text/html", ""]) -> None:
    global header, option_present
    header = value
    primary, options = parse_options_header(dump_options_header(value, {"a": "a"}))
    option_present = primary == value and options.get("a") == "a"

def option_survives_roundtrip() -> bool:
    return option_present
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant option_survives_roundtrip is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  header = 'text/html'
  option_present = True

State 2: <roundtrip('')>
  header = ''
  option_present = False

3 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Only return early when there are no parameters left to parse, not when the primary value is empty. `src/werkzeug/http.py`
```diff
--- a/src/werkzeug/http.py
+++ b/src/werkzeug/http.py
@@ -517,7 +517,7 @@
     value = value.strip(" \t")
     rest = rest.strip(" \t")
 
-    if not value or not rest:
+    if not rest:
         # empty (invalid) value, or value without options
         return value, {}
```

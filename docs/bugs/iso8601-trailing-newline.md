---
library: iso8601
version: 2.1.0
stars: 35
downloads: 10929554
fix: "+1 −1"
engine: python
blocked: "tla-py can't translate the except clause on line 11"
---
# iso8601.parse_date accepts a trailing newline after an ISO 8601 timestamp.

`parse_date("2024-01-01T12:00:00Z\n")` returns a UTC datetime instead of raising `ParseError`. A trailing newline is not part of an ISO 8601 date string.

## The bug
The top-level `ISO8601_REGEX` ends in `$`, so Python also matches it just before a final newline. Confirmed on iso8601 2.1.0.

## The model
The action parses a timestamp with a trailing newline and catches `ParseError`; the invariant requires that input to be rejected. The source is [`iso8601/iso8601.py`](https://github.com/micktwomey/pyiso8601/blob/00c9262b9ad141f287b3263be7f2244fa01988c2/iso8601/iso8601.py).

```python
from typing import Literal
import iso8601

status = "ok"

def parse(value: Literal["2024-01-01T12:00:00Z\n"]) -> None:
    global status
    try:
        iso8601.parse_date(value)
        status = "accepted"
    except iso8601.ParseError:
        status = "rejected"

def rejects_trailing_newline() -> bool:
    return status != "accepted"
```

## What tla-py found
```text
Checking model.py: 1 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant rejects_trailing_newline is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  status = 'ok'

State 2: <parse('2024-01-01T12:00:00Z\n')>
  status = 'accepted'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Anchor the regex with `\Z` instead of `$`. `iso8601/iso8601.py`
```diff
--- a/iso8601/iso8601.py
+++ b/iso8601/iso8601.py
@@ -58,7 +58,7 @@ ISO8601_REGEX = re.compile(
             )
         ){0,1}  # YYYY-MM
     ){0,1}  # YYYY only
-    $
+    \Z
     """,
     re.VERBOSE,
 )
```

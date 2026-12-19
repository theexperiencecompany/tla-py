---
library: iso8601
version: 2.1.0
stars: 35
downloads: 10929554
fix: "+1 −2"
engine: python
blocked: "tla-py can't translate the except clause on line 10"
---
# iso8601 accepts a timezone offset ending in a dangling colon.

`parse_date("2024-01-01T12:00:00+05:")` returns `2024-01-01T12:00:00+05:00`. The colon introduces minutes but none are present, so this is not a valid ISO 8601 offset.

## The bug
The timezone part of `ISO8601_REGEX` makes the colon and the two-minute digits independently optional, so `+05:` matches as `+05:00`. Confirmed on iso8601 2.1.0.

## The model
The action parses a timestamp ending in `+05:` and catches `ParseError`; the invariant forbids the library from producing a valid `+05:00` result. The source is [`iso8601/iso8601.py`](https://github.com/micktwomey/pyiso8601/blob/00c9262b9ad141f287b3263be7f2244fa01988c2/iso8601/iso8601.py).

```python
from typing import Literal
import iso8601

result = "ok"

def parse(value: Literal["2024-01-01T12:00:00+05:"]) -> None:
    global result
    try:
        result = iso8601.parse_date(value).isoformat()
    except iso8601.ParseError:
        result = "rejected"

def rejects_dangling_offset_colon() -> bool:
    return result != "2024-01-01T12:00:00+05:00"
```

## What tla-py found
```text
Checking model.py: 1 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant rejects_dangling_offset_colon is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  result = 'ok'

State 2: <parse('2024-01-01T12:00:00+05:')>
  result = '2024-01-01T12:00:00+05:00'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Make the colon and two minute digits one optional group. `iso8601/iso8601.py`
```diff
--- a/iso8601/iso8601.py
+++ b/iso8601/iso8601.py
@@ -47,8 +47,7 @@ ISO8601_REGEX = re.compile(
                         (
                             (?P<tz_sign>[-+])
                             (?P<tz_hour>[0-9]{2})
-                            :{0,1}
-                            (?P<tz_minute>[0-9]{2}){0,1}
+                            (?::?(?P<tz_minute>[0-9]{2}))?
                         )
                     ){0,1}
```

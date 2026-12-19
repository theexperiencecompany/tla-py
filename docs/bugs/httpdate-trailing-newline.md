---
library: httpdate
version: 1.2.0
stars: 2
downloads: 15468
fix: "+3 −3"
engine: python
blocked: "tla-py can't translate the method .is_valid_httpdate (line 10)"
---
# httpdate accepts an HTTP date followed by a trailing newline.

`is_valid_httpdate("Sun, 06 Nov 1994 08:49:37 GMT\n")` returns True, and `httpdate_to_unixtime` parses it as 784111777. RFC 9110 HTTP dates must not have additional whitespace, and the README explicitly says so.

## The bug
All three HTTP-date regexes end in `$`, which in Python also matches immediately before a final newline. The parser therefore accepts a header value containing an extra line break. Confirmed on httpdate 1.2.0.

## The model
The action validates both a normal IMF-fixdate and the same string with a trailing newline, and the invariant requires acceptance only when no trailing newline is present. The source is [`src/httpdate/httpdate.py`](https://github.com/jamielinux/httpdate/blob/f73d73187a15984cc1c073cd2819b9d39bb3639a/src/httpdate/httpdate.py).

```python
from typing import Literal
import httpdate

text = "Sun, 06 Nov 1994 08:49:37 GMT"
accepted = True

def inspect(date: Literal["Sun, 06 Nov 1994 08:49:37 GMT", "Sun, 06 Nov 1994 08:49:37 GMT\n"]) -> None:
    global text, accepted
    text = date
    accepted = httpdate.is_valid_httpdate(date)

def accepted_iff_no_trailing_newline() -> bool:
    return accepted == (text == "Sun, 06 Nov 1994 08:49:37 GMT")
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant accepted_iff_no_trailing_newline is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  text = 'Sun, 06 Nov 1994 08:49:37 GMT'
  accepted = True

State 2: <inspect('Sun, 06 Nov 1994 08:49:37 GMT\n')>
  text = 'Sun, 06 Nov 1994 08:49:37 GMT\n'
  accepted = True

3 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
End each HTTP-date regex with `\Z` so only the true end of the string matches. `src/httpdate/httpdate.py`
```diff
--- a/src/httpdate/httpdate.py
+++ b/src/httpdate/httpdate.py
@@ -39,19 +39,19 @@ RFC9110: Dict[str, Dict[str, str]] = {
     "IMF-fixdate": {
         # Sun, 06 Nov 1994 08:49:37 GMT
         # group1=weekday, group2=day, group3=month, group4=remainder
-        "regex": r"^(\w{3}), (\d{2}) (\w{3}) (\d{4} \d{2}:\d{2}:\d{2} GMT)$",
+        "regex": r"^(\w{3}), (\d{2}) (\w{3}) (\d{4} \d{2}:\d{2}:\d{2} GMT)\Z",
         "strptime": "%d %m %Y %H:%M:%S %Z",
     },
     "rfc850-date": {
         # Sunday, 06-Nov-94 08:49:37 GMT
         # group1=weekday, group2=date, group3=time
-        "regex": r"^(\w+), (\d{2}-\w{3}-\d{2}) (\d{2}:\d{2}:\d{2}) GMT$",
+        "regex": r"^(\w+), (\d{2}-\w{3}-\d{2}) (\d{2}:\d{2}:\d{2}) GMT\Z",
         "strptime": "%d-%m-%Y %H:%M:%S %Z",  # use %Y instead of %y (see below)
     },
     "asctime-date": {
         # Sun Nov  6 08:49:37 1994
         # group1=weekday, group2=month, group3=remainder
-        "regex": r"^(\w{3}) (\w{3}) ((\d{2}| \d{1}) \d{2}:\d{2}:\d{2} \d{4})$",
+        "regex": r"^(\w{3}) (\w{3}) ((\d{2}| \d{1}) \d{2}:\d{2}:\d{2} \d{4})\Z",
         "strptime": "%m %d %H:%M:%S %Y",
     },
 }
```

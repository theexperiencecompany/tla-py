---
library: httpdate
version: 1.2.0
stars: 2
downloads: 15468
fix: "+1 −1"
engine: python
blocked: "tla-py can't translate the method .isascii (line 13)"
---
# httpdate accepts non-ASCII digits in HTTP dates.

`is_valid_httpdate("Sun, 06 Nov ١٩٩٤ 08:49:37 GMT")` returns True and `httpdate_to_unixtime` returns 784111777. RFC 9110's IMF-fixdate uses ASCII `DIGIT`, so this Arabic-Indic year is not a valid HTTP date.

## The bug
The regexes use `\d` and `\w` without `re.ASCII`; Python `\d` matches Unicode decimal digits, and `int()` and `time.strptime()` accept them. Confirmed on httpdate 1.2.0.

## The model
The action validates a date whose year uses Arabic-Indic digits, and the invariant requires the validator to agree with the string's ASCII status. The source is [`src/httpdate/httpdate.py`](https://github.com/jamielinux/httpdate/blob/f73d73187a15984cc1c073cd2819b9d39bb3639a/src/httpdate/httpdate.py).

```python
from typing import Literal
import httpdate

text = "Sun, 06 Nov 1994 08:49:37 GMT"
accepted = True

def inspect(date: Literal["Sun, 06 Nov ١٩٩٤ 08:49:37 GMT"]) -> None:
    global text, accepted
    text = date
    accepted = httpdate.is_valid_httpdate(date)

def digits_must_be_ascii() -> bool:
    return accepted == text.isascii()
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant digits_must_be_ascii is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  text = 'Sun, 06 Nov 1994 08:49:37 GMT'
  accepted = True

State 2: <inspect('Sun, 06 Nov ١٩٩٤ 08:49:37 GMT')>
  text = 'Sun, 06 Nov ١٩٩٤ 08:49:37 GMT'
  accepted = True

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Pass `re.ASCII` to `re.match` so `\d` and `\w` match only ASCII characters. `src/httpdate/httpdate.py`
```diff
--- a/src/httpdate/httpdate.py
+++ b/src/httpdate/httpdate.py
@@ -241,7 +241,7 @@ def httpdate_to_unixtime(httpdate: str) -> int:
         raise TypeError(msg)
 
     for key, fields in RFC9110.items():
-        matches: Optional[Match[str]] = re.match(fields["regex"], httpdate)
+        matches: Optional[Match[str]] = re.match(fields["regex"], httpdate, re.ASCII)
         if matches:
             try:
                 _httpdate: str = _normalize_for_strptime(key, matches)
```

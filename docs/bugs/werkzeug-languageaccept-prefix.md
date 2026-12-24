---
category: correctness
library: werkzeug
version: 3.1.9
stars: 6892
downloads: 229673619
verified: 2026-12-20
fix: "+5 −1"
engine: python
blocked: "LanguageAccept subclasses list, which tla-py doesn't translate"
found_by: documented fallback behavior
issue: none
issue_reason: skipped
---
# werkzeug `LanguageAccept.best_match` returns `'eng'` instead of the supported `'en-US'`

`LanguageAccept([("en", 1)]).best_match(["eng", "en-US"])` returns `"eng"`, an unsupported value, even though `"en-US"` is in the offered list and matches the accepted primary language `en`. The docstring says the fallback matches primary tags and returns the corresponding original value.

## The bug
After matching primary tags, the fallback uses `item.startswith(result)` to select the original offer. That picks `eng` because it happens to begin with `en`, even though its primary language tag is `eng`, not `en`. The result also depends on which unsupported offer happens to come first. Confirmed on werkzeug 3.1.9.

## The model
The action calls `best_match` with `eng` before and after a valid `en-US` offer; the invariant requires the result to be the supported `en-US`. The source is [`src/werkzeug/datastructures/accept.py`](https://github.com/pallets/werkzeug/blob/0f43c6ebd426039e4b99ec22535c2c8a2ec2f69f/src/werkzeug/datastructures/accept.py).

```python
from typing import Literal
from werkzeug.datastructures import LanguageAccept

checked = False
best = ""

def match(order: Literal["eng-first", "en-US-first"]) -> None:
    global checked, best
    checked = True
    if order == "eng-first":
        options = ["eng", "en-US"]
    else:
        options = ["en-US", "eng"]
    best = LanguageAccept([("en", 1.0)]).best_match(options)

def selects_supported_language() -> bool:
    return not checked or best == "en-US"
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant selects_supported_language is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  checked = False
  best = ''

State 2: <match('eng-first')>
  checked = True
  best = 'eng'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Select the offer whose primary language tag equals the matched primary tag instead of any offer that prefixes it. `src/werkzeug/datastructures/accept.py`
```diff
--- a/src/werkzeug/datastructures/accept.py
+++ b/src/werkzeug/datastructures/accept.py
@@ -332,7 +332,11 @@
         # Return a value from the original match list. Find the first
         # original value that starts with the matched primary tag.
         if result is not None:
-            return next(item for item in matches if item.startswith(result))
+            return next(
+                item
+                for item in matches
+                if _locale_delim_re.split(item, 1)[0] == result
+            )
 
         return default
```

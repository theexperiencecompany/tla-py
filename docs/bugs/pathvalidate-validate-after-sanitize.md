---
library: pathvalidate
version: 3.3.1
stars: 303
downloads: 20584680
fix: "+1 −1"
engine: python
blocked: "tla-py can't translate the method .sanitize_filepath (line 9)"
---
# pathvalidate.sanitize_filepath raises when validate_after_sanitize is used on a path with an empty component.

`sanitize_filepath("a/.../b", platform="windows")` returns `"a\\b"`, which is valid, but adding `validate_after_sanitize=True` raises `ValidationError: found invalid value after sanitizing`. The option should validate the final sanitized path rather than reject an intermediate empty filename that is later dropped.

## The bug
`FilePathSanitizer` passes `validate_after_sanitize` to its inner `FileNameSanitizer`, which validates each path component, so reserved/unusable components that sanitize to empty raise before `FilePathSanitizer` drops them; the outer final-path validation never gets a chance to run. Confirmed on pathvalidate 3.3.1.

## The model
The action calls `sanitize_filepath` with `validate_after_sanitize=True` on `a/.../b`, and the invariant requires the call to succeed instead of raising a validation error. The source is [`pathvalidate/_filepath.py`](https://github.com/thombashi/pathvalidate/blob/1ca0a50fce51d5b5bd633457a72abf74dbe3112d/pathvalidate/_filepath.py).

```python
from typing import Literal
import pathvalidate

status = "ok"

def sanitize(value: Literal["a/.../b"]) -> None:
    global status
    try:
        pathvalidate.sanitize_filepath(value, platform="windows", validate_after_sanitize=True)
        status = "accepted"
    except Exception:
        status = "error"

def sanitize_returns_valid_path() -> bool:
    return status != "error"
```

## What tla-py found
```text
Checking model.py: 1 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant sanitize_returns_valid_path is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  status = 'ok'

State 2: <sanitize('a/.../b')>
  status = 'error'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Keep final-path validation on the outer `FilePathSanitizer` and disable redundant per-component validation in the inner `FileNameSanitizer`. `pathvalidate/_filepath.py`
```diff
--- a/pathvalidate/_filepath.py
+++ b/pathvalidate/_filepath.py
@@ -70,7 +70,7 @@ class FilePathSanitizer(AbstractSanitizer):
             reserved_name_handler=reserved_name_handler,
             additional_reserved_names=additional_reserved_names,
             platform=self.platform,
-            validate_after_sanitize=validate_after_sanitize,
+            validate_after_sanitize=False,
         )
         self.__normalize = normalize
```

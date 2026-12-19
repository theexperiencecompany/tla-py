---
library: inflection
version: 0.6.1
stars: 526
downloads: 44434856
fix: "+2 −1"
engine: python
blocked: "tla-py can't translate the method .join (line 10)"
found_by: idempotent
---
# inflection.titleize is not idempotent on digit-letter boundaries.

`titleize("3d")` returns `"3D"`, but `titleize("3D")` returns `"3 D"`. Ordinary inputs such as `"3d printing"` and `"version2beta"` change on the second call (`"3D Printing"` to `"3 D Printing"`, `"Version2Beta"` to `"Version2 Beta"`).

## The bug
`titleize` underscores the input, then calls Python's `.title()`, which capitalizes the letter after a digit; `underscore` splits a digit followed by uppercase into separate words (`Area51Controller` becomes `area51_controller`), so the next `titleize` inserts a space. The docstring describes `titleize` as capitalize-all-words title formatting, and the project's tests already treat digit/uppercase transitions as word boundaries (`1STREET` becomes `1 Street`); a second pass should not rewrite the first. Confirmed on inflection 0.6.1.

## The model
The action joins every sequence up to three characters from `3`, `d`, `0`, `a`, `A`, and space, calls `titleize` twice, and the invariant requires the two results to be equal. The source is [`inflection/__init__.py`](https://github.com/jpvanhal/inflection/blob/1d1699df2a988bc3038326d1663ee2510df33a69/inflection/__init__.py).

```python
from typing import Literal
import inflection

text = ""
first = ""
second = ""

def title(chars: list[Literal["3", "d", "0", "a", "A", " "]]) -> None:
    global text, first, second
    text = "".join(chars)
    first = inflection.titleize(text)
    second = inflection.titleize(first)

def stable() -> bool:
    return first == second
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant stable is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  text = ''
  first = ''
  second = ''

State 2: <title(['3', 'd'])>
  text = '3d'
  first = '3D'
  second = '3 D'

10 states generated, 9 distinct states found, 7 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 259 distinct states and finds no violation.

## The fix
Apply the ordinal-lowercasing pass before inserting a space between a digit and an uppercase letter. `inflection/__init__.py`
```diff
--- a/inflection/__init__.py
+++ b/inflection/__init__.py
@@ -384,7 +384,8 @@
         lambda match: match.group(1).capitalize(),
         humanize(underscore(word)).title()
     )
-    return re.sub(ordinal, lambda match: match.group(0).lower(), title)
+    title = re.sub(ordinal, lambda match: match.group(0).lower(), title)
+    return re.sub(r"(?<=\d)([A-Z])", r" \1", title)
 
 
 def transliterate(string: str) -> str:
```

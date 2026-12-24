---
category: correctness
library: rich
version: 15.0.0
stars: 58119
downloads: 641939172
verified: 2026-12-21
fix: +3 −1
engine: python
blocked: "tla-py crashed translating rich.text.Text: AttributeError: 'functools._lru_cache_wrapper' object has no attribute '__code__'"
found_by: documented return contract
---
# Rich `Text.highlight_words([])` reports 6 matches and adds 6 empty spans on a 5-character string

`Text("hello").highlight_words([], style="red")` returns `6` and adds six zero-length spans (one at every offset from 0 through 5) instead of doing nothing. Passing `[""]` does the same, because joining the escaped words produces an empty regular expression.

## The bug
`highlight_words` is documented as "Highlight words with a style" and "Returns: int: Number of words highlighted." With an empty word list there are no words to highlight, but `"|".join(...)` is `""`, `re.finditer("", "hello")` matches at every boundary, and each match appends an empty `Span`. Confirmed on rich 15.0.0 with `Text("hello")`: count 6, spans 6.

## The model
The action highlights an empty list, a list containing an empty string, and a normal word on `Text("hello")`; the invariant requires the empty cases to return zero and add zero spans.

```python
from typing import Literal
from rich.text import Text

kind = ""
count = 0
spans = 0

def highlight(choice: Literal["empty", "empty_string", "normal"]) -> None:
    global kind, count, spans
    kind = choice
    text = Text("hello")
    if choice == "empty":
        words = []
    elif choice == "empty_string":
        words = [""]
    else:
        words = ["hello"]
    count = text.highlight_words(words, style="red")
    spans = len(text.spans)

def nothing_highlighted() -> bool:
    return kind == "normal" or (count == 0 and spans == 0)
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant nothing_highlighted is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  kind = ''
  count = 0
  spans = 0

State 2: <highlight('empty')>
  kind = 'empty'
  count = 6
  spans = 6

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 4 distinct states and finds no violation.

## The fix
Drop empty words before building the alternation and return 0 when the resulting pattern is empty. `rich/text.py`
```diff
--- a/rich/text.py
+++ b/rich/text.py
@@ -647,7 +647,9 @@
         Returns:
             int: Number of words highlighted.
         """
-        re_words = "|".join(re.escape(word) for word in words)
+        re_words = "|".join(re.escape(word) for word in words if word)
+        if not re_words:
+            return 0
         add_span = self._spans.append
         count = 0
         _Span = Span
```

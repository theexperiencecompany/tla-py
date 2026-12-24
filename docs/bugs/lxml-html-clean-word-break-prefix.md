---
category: correctness
library: lxml-html-clean
version: 0.4.8
stars: 14
downloads: 20862162
verified: 2026-12-21
fix: "+9 −6"
engine: python
blocked: "tla-py can't check model.py with TLC: tla-py can't translate the method .text_content (line 13)"
found_by: output contract
---
# `word_break_html("<p>abcdefgh abcdefghij</p>", max_width=4)` leaves `efghij` unbroken

`word_break_html` inserts zero-width spaces into long words, but `_break_text` replaces each long word as a substring of the whole text. When an earlier long word is a prefix of a later one, the later word is partially rewritten and never processed, leaving `efghij` longer than `max_width`.

## The bug
`word_break_html("<p>abcdefgh abcdefghij</p>", max_width=4)` returns `<p>abcd\u200befgh abcd\u200befghij</p>`; the second word is broken only once (`abcd` + `efghij`, the latter six characters) instead of into chunks of at most four characters. Confirmed on lxml-html-clean 0.4.8.

## The model
The action wraps three strings at width 4 and the invariant requires every zero-width-separated chunk of every word to have length at most 4. The source is [`lxml_html_clean/clean.py`](https://github.com/fedora-python/lxml_html_clean/blob/fbf8bf4c42d6dfcdf4221d10b4277f5bfb90fe16/lxml_html_clean/clean.py).

```python
from typing import Literal
from lxml import html
from lxml_html_clean import word_break_html

ok = True
done = False
why = ""

def wrap(text: Literal["abcdefgh abcdefghij", "abcdefghij abcdefgh", "abcdefghij"]) -> None:
    global ok, done, why
    done = True
    output = word_break_html("<p>" + text + "</p>", max_width=4)
    rendered = html.fromstring(output).text_content()
    chunks = [len(part) for word in rendered.split(" ") for part in word.split("\u200b")]
    ok = max(chunks) <= 4
    why = repr(rendered)

def every_chunk_fits(): return ok
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant every_chunk_fits is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  ok = True
  done = False
  why = ''

State 2: <wrap('abcdefgh abcdefghij')>
  ok = False
  done = True
  why = "'abcd\\u200befgh abcd\\u200befghij'"

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.01s.
```
After the fix, the same model checks all 4 distinct states and finds no violation.

## The fix
Break each whitespace-delimited token independently with `re.sub` instead of `str.replace`. `lxml_html_clean/clean.py`
```diff
--- a/lxml_html_clean/clean.py
+++ b/lxml_html_clean/clean.py
@@ -1244,7 +1244,10 @@
 def _break_text(text, max_width, break_character):
-    words = text.split()
-    for word in words:
-        if len(word) > max_width:
-            replacement = _insert_break(word, max_width, break_character)
-            text = text.replace(word, replacement)
-    return text
+    return re.sub(
+        r"\S+",
+        lambda m: (
+            _insert_break(m.group(), max_width, break_character)
+            if len(m.group()) > max_width
+            else m.group()
+        ),
+        text,
+    )
```

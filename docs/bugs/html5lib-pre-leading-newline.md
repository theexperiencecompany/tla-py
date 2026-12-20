---
category: correctness
library: html5lib
version: 1.1
stars: 1223
downloads: 28203561
verified: 2026-12-20
fix: "+4 −0"
engine: python
blocked: "tla-py can't check model.py with TLC: in html5lib.treebuilders.getTreeBuilder: it reads minidom, which its module doesn't define (an import inside the function?)"
found_by: roundtrip
issue: html5lib/html5lib-python#618
---
# html5lib serializes `<pre>\n\nfoo</pre>` as `<pre>\nfoo</pre>`, dropping a line on every round trip.

`html5lib.parseFragment("<pre>\n\nfoo</pre>")` keeps the text `"\nfoo"` (the parser strips one leading newline after `<pre>`). Serializing that tree returns `"<pre>\nfoo</pre>"` instead of `"<pre>\n\nfoo</pre>"`, and parsing the result gives the text `"foo"`. Each parse/serialize pass loses one more leading newline, and the same happens for `<textarea>` and `<listing>`.

## The bug
A caller that parses an HTML code block whose first line is blank and serializes it again gets HTML that is missing a newline, and re-parsing it loses the blank line. The HTML fragment serialization algorithm requires the serializer to emit an extra U+000A after a `pre`, `textarea` or `listing` start tag when the element's first text node starts with U+000A, because the parser ignores exactly one such newline. html5lib's `HTMLSerializer.serialize` emitted the first text token without that extra newline. Confirmed on html5lib 1.1 (and its current main branch).

## The model
The action parses `<pre>` with two possible bodies, serializes the tree, reparses the output and requires the element's text to be unchanged. The source is [`html5lib/serializer.py`](https://github.com/html5lib/html5lib-python/blob/f87487a4ada2d6cf223bdd182774a01ba3c84618/html5lib/serializer.py).

```python
from typing import Literal
import html5lib

status = "ok"
first = ""
second = ""

def round_trip(text: Literal["foo", "\n\nfoo"]) -> None:
    global status, first, second
    fragment = html5lib.parseFragment("<pre>" + text + "</pre>", treebuilder="etree")
    first = fragment[0].text or ""
    out = html5lib.serialize(fragment, tree="etree", omit_optional_tags=False)
    again = html5lib.parseFragment(out, treebuilder="etree")
    second = again[0].text or ""
    status = "ok" if first == second else "bad"

def keeps_text() -> bool:
    return status == "ok"
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant keeps_text is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  status = 'ok'
  first = ''
  second = ''

State 2: <round_trip('\n\nfoo')>
  status = 'bad'
  first = '\nfoo'
  second = 'foo'

3 states generated, 3 distinct states found, 1 states left on queue.
The depth of the state graph search is 2. Finished in 0.02s.
```
After the fix, the same model checks all 3 distinct states and finds no violation.

## The fix
Track when a `pre`, `textarea` or `listing` start tag has just been written and, if its first character token starts with a newline, emit one extra newline before it. `html5lib/serializer.py`
```diff
--- a/html5lib/serializer.py
+++ b/html5lib/serializer.py
@@ -240,6 +240,7 @@
         self.encoding = encoding
         in_cdata = False
         self.errors = []
+        after_pre = False
 
         if encoding and self.inject_meta_charset:
             from .filters.inject_meta_charset import Filter
@@ -264,6 +265,9 @@
 
         for token in treewalker:
             type = token["type"]
+            if after_pre and type in ("Characters", "SpaceCharacters") and token["data"].startswith("\n"):
+                yield self.encodeStrict("\n")
+            after_pre = type == "StartTag" and token["name"] in ("pre", "textarea", "listing")
             if type == "Doctype":
                 doctype = "<!DOCTYPE %s" % token["name"]
 
```

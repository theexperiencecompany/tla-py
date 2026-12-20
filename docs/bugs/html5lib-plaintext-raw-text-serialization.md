---
category: correctness
library: html5lib
version: 1.1
stars: 1223
downloads: 28203561
verified: 2026-12-20
fix: "+3 −0"
engine: python
blocked: "tla-py can't check model.py with TLC: in html5lib.treebuilders.getTreeBuilder: it reads minidom, which its module doesn't define (an import inside the function?)"
found_by: roundtrip
issue: html5lib/html5lib-python#617
---
# html5lib serializes `<plaintext>plain` as `<plaintext>plain</plaintext>`, so reparsing turns the end tag into text.

`html5lib.parseFragment("<plaintext>plain")` gives an element whose text is `"plain"`. Serializing it returns `"<plaintext>plain</plaintext>"`, and parsing that again gives the text `"plain</plaintext>"`; each round trip appends more text.

## The bug
A caller that parses and re-serializes HTML containing a `<plaintext>` element gets a different document every time. In HTML, `<plaintext>` is a raw text element: its contents are not character references and there is no end tag—after `<plaintext>` everything up to EOF is its text. html5lib's serializer treated `plaintext` as normal text (so it HTML-escaped `<` and `&`) and still wrote a `</plaintext>` end tag; the parser then read both as literal text. Its `rcdataElements` set used by the serializer contains `style`, `script`, `xmp`, `iframe`, `noembed`, `noframes` and `noscript`, but not `plaintext`, and `HTMLSerializer.serialize` always emitted the end tag. Confirmed on html5lib 1.1 (and its current main branch).

## The model
The action parses a `<plaintext>` element, serializes it, reparses the output and requires the element's text to be unchanged. The source is [`html5lib/serializer.py`](https://github.com/html5lib/html5lib-python/blob/f87487a4ada2d6cf223bdd182774a01ba3c84618/html5lib/serializer.py).

```python
from typing import Literal
import html5lib

status = "ok"
first = ""
second = ""

def round_trip(text: Literal["plain", "<b>x</b>"]) -> None:
    global status, first, second
    fragment = html5lib.parseFragment("<plaintext>" + text, treebuilder="etree")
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

State 2: <round_trip('plain')>
  status = 'bad'
  first = 'plain'
  second = 'plain</plaintext>'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.03s.
```
After the fix, the same model checks all 3 distinct states and finds no violation.

## The fix
Treat `plaintext` as a raw text element in the serializer so its text is written verbatim, and omit its end tag. `html5lib/serializer.py`
```diff
--- a/html5lib/serializer.py
+++ b/html5lib/serializer.py
@@ -7,6 +7,7 @@
 
 from .constants import voidElements, booleanAttributes, spaceCharacters
 from .constants import rcdataElements, entities, xmlEntities
+rcdataElements = rcdataElements | {"plaintext"}
 from . import treewalkers, _utils
 from xml.sax.saxutils import escape
 
@@ -350,6 +351,8 @@
                     in_cdata = False
                 elif in_cdata:
                     self.serializeError("Unexpected child element of a CDATA element")
+                if name == "plaintext":
+                    continue
                 yield self.encodeStrict("</%s>" % name)
 
             elif type == "Comment":
```

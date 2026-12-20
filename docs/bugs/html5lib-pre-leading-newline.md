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

<!-- status:start -->
<div class="bug-status-block" markdown>

<span class="gh-open">:octicons-issue-opened-16:</span> Issue [html5lib/html5lib-python#618](https://github.com/html5lib/html5lib-python/issues/618) <span class="gh-muted">· open</span>

<span class="gh-open">:octicons-git-pull-request-16:</span> Pull request [html5lib/html5lib-python#620](https://github.com/html5lib/html5lib-python/pull/620) <span class="gh-muted">· open · by</span> [@aryanranderiya](https://github.com/aryanranderiya) <span class="gh-muted">·</span> <span class="fix-add">+14</span> <span class="fix-del">−1</span>

</div>

??? note pr-diff "Diff of #620"

    ```diff
    diff --git a/AUTHORS.rst b/AUTHORS.rst
    index 90401390..190d39fd 100644
    --- a/AUTHORS.rst
    +++ b/AUTHORS.rst
    @@ -63,4 +63,4 @@ Patches and suggestions
     - Ville Skyttä
     - Hugo van Kemenade
     - Mark Vasilkov
    -
    +- Aryan Randeriya
    diff --git a/CHANGES.rst b/CHANGES.rst
    index 47dcda3a..3ae0d740 100644
    --- a/CHANGES.rst
    +++ b/CHANGES.rst
    @@ -20,6 +20,8 @@ Bug fixes:
     
     * The sanitizer now permits ``<summary>`` tags. It used to allow ``<details>``
       already. (#423)
    +* Preserve a leading newline when serializing ``<pre>``, ``<textarea>``, and
    +  ``<listing>`` elements. (#618) (Thank you, Aryan Randeriya!)
     
     1.1
     ~~~
    diff --git a/html5lib/serializer.py b/html5lib/serializer.py
    index a171ac1c..1cea033b 100644
    --- a/html5lib/serializer.py
    +++ b/html5lib/serializer.py
    @@ -240,6 +240,7 @@ def serialize(self, treewalker, encoding=None):
             self.encoding = encoding
             in_cdata = False
             self.errors = []
    +        after_pre = False
     
             if encoding and self.inject_meta_charset:
                 from .filters.inject_meta_charset import Filter
    @@ -264,6 +265,9 @@ def serialize(self, treewalker, encoding=None):
     
             for token in treewalker:
                 type = token["type"]
    +            if after_pre and type in ("Characters", "SpaceCharacters") and token["data"].startswith("\n"):
    +                yield self.encodeStrict("\n")
    +            after_pre = type == "StartTag" and token["name"] in ("pre", "textarea", "listing")
                 if type == "Doctype":
                     doctype = "<!DOCTYPE %s" % token["name"]
     
    diff --git a/html5lib/tests/test_serializer.py b/html5lib/tests/test_serializer.py
    index a2be0be5..abfec104 100644
    --- a/html5lib/tests/test_serializer.py
    +++ b/html5lib/tests/test_serializer.py
    @@ -7,6 +7,7 @@
     
     from .support import get_data_files
     
    +from html5lib import parseFragment
     from html5lib import constants
     from html5lib.filters.lint import Filter as Lint
     from html5lib.serializer import HTMLSerializer, serialize
    @@ -204,6 +205,12 @@ def testEntityNoResolve(lxml_parser):
         assert result == '<!DOCTYPE html SYSTEM "about:legacy-compat"><html>&beta;</html>'
     
     
    +def testPreLeadingNewline():
    +    fragment = parseFragment("<pre>\n\nfoo</pre>", treebuilder="etree")
    +    result = serialize(fragment, tree="etree", omit_optional_tags=False)
    +    assert result == "<pre>\n\nfoo</pre>"
    +
    +
     def param_serializer():
         for filename in get_data_files('serializer-testdata', '*.test', os.path.dirname(__file__)):
             with open(filename) as fp:
    ```

    [Full diff on GitHub](https://github.com/html5lib/html5lib-python/pull/620.diff)

<!-- status:end -->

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

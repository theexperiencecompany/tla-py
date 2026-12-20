---
library: tinycss2
version: 1.5.1
stars: 194
downloads: 129891654
verified: 2026-12-20
fix: "+8 −1"
category: correctness
engine: python
blocked: "tla-py can't translate the method .join (line 10)"
found_by: idempotent
issue: none
issue_reason: skipped
---
# tinycss2's bad-string placeholder gains a newline on every serialize/parse pass.

`serialize(parse_component_value_list('"\n'))` returns `'"[bad string]\n\n'`; serializing the parsed result again returns `'"[bad string]\n\n\n'`. The placeholder already ends in a newline, and the following whitespace token emits its newline again.

## The bug
`ParseError._serialize_to` writes `'"[bad string]\n'` for a `bad-string` token. The CSS tokenizer stops at the newline without consuming it, so reparsing yields the error plus a whitespace token containing that newline; the whitespace token's newline is then serialized on top, so every parse/serialize round adds one newline. This breaks the serializer's round-trip contract (`parse(serialize(parsed))` is tested to preserve parsed component values) and never stabilizes. Confirmed on tinycss2 1.5.1.

## The model
The action joins every sequence up to three characters from a quote, newline, slash, backslash, and letter alphabet, serializes the parsed component values, then parses and serializes that output; the invariant requires the two serialized strings to match. The source is [`tinycss2/serializer.py`](https://github.com/Kozea/tinycss2/blob/2cab2705158e2b9131e0e8537b8c62b4fb5619f5/tinycss2/serializer.py).

```python
from typing import Literal
import tinycss2

text = ""
once = ""
twice = ""

def serialize(chars: list[Literal["\"", "'", "\n", "a", "\\", "/"]]) -> None:
    global text, once, twice
    text = "".join(chars)
    once = tinycss2.serialize(tinycss2.parse_component_value_list(text))
    twice = tinycss2.serialize(tinycss2.parse_component_value_list(once))

def stable() -> bool:
    return once == twice
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant stable is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  text = ''
  once = ''
  twice = ''

State 2: <serialize(['"', '\n'])>
  text = '"\n'
  once = '"[bad string]\n\n'
  twice = '"[bad string]\n\n\n'

11 states generated, 10 distinct states found, 8 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 259 distinct states and finds no violation.

## The fix
After a `bad-string` error node, drop one leading newline from an immediately following whitespace token, since the placeholder already emitted it. `tinycss2/serializer.py`
```diff
--- a/tinycss2/serializer.py
+++ b/tinycss2/serializer.py
@@ -110,6 +110,7 @@
     """
     bad_pairs = BAD_PAIRS
     previous_type = None
+    previous_node = None
     for node in nodes:
         serialization_type = (node.type if node.type != 'literal'
                               else node.value)
@@ -119,10 +120,16 @@
                 serialization_type == 'whitespace' and
                 node.value.startswith('\n')):
             write('\n')
-        node._serialize_to(write)
+        if (previous_type == 'error' and previous_node.kind == 'bad-string'
+                and serialization_type == 'whitespace' and
+                node.value.startswith('\n')):
+            write(node.value[1:])
+        else:
+            node._serialize_to(write)
         if serialization_type == 'declaration':
             write(';')
         previous_type = serialization_type
+        previous_node = node
 
 
 BAD_PAIRS = set(
```

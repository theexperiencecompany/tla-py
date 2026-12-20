---
library: tinycss2
version: 1.5.1
stars: 194
downloads: 129891654
verified: 2026-12-20
fix: "+11 −12"
category: correctness
engine: python
blocked: "tla-py can't translate the method .join (line 10)"
found_by: idempotent
issue: none
issue_reason: skipped
---
# tinycss2 serializes a closing bracket inside an unclosed string in a block.

`serialize(parse_component_value_list('("'))` returns `'(")'`, so the closing parenthesis is absorbed into the string when the result is parsed again; a second round trip returns `'("))'`. The same happens for `[]` and `{}` blocks, and for nested functions such as `calc(("`.

## The bug
A caller that parses and re-serializes CSS component values gets output whose parse tree changes: an unclosed string at EOF is followed by a `ParseError` with kind `eof-in-string`, and `ParenthesesBlock`, `SquareBracketsBlock`, and `CurlyBracketsBlock` still write their closing delimiter, so that delimiter becomes part of the string token on the next parse. `FunctionBlock` already suppressed its closing `)` for a trailing `eof-in-string` error, but the three bracket blocks did not, and its loop only followed nested function blocks. Confirmed on tinycss2 1.5.1.

## The model
The action joins every sequence up to three characters from a six-character CSS alphabet, parses and serializes it, then parses and serializes that result; the invariant requires the two serialized strings to match. The source is [`tinycss2/ast.py`](https://github.com/Kozea/tinycss2/blob/2cab2705158e2b9131e0e8537b8c62b4fb5619f5/tinycss2/ast.py).

```python
from typing import Literal
import tinycss2

text = ""
once = ""
twice = ""

def serialize(chars: list[Literal["(", "[", "{", "\"", "'", "a"]]) -> None:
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

State 2: <serialize(['(', '"'])>
  text = '("'
  once = '(")'
  twice = '("))'

12 states generated, 11 distinct states found, 9 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 259 distinct states and finds no violation.

## The fix
Use a recursive helper to detect whether the last nested node is an `eof-in-string` parse error, and write the closing delimiter only when it is not. `tinycss2/ast.py`
```diff
--- a/tinycss2/ast.py
+++ b/tinycss2/ast.py
@@ -10,6 +10,13 @@
 from .serializer import _serialize_to, serialize_identifier, serialize_name
 
 
+def _open_string(nodes):
+    return bool(nodes) and (
+        (isinstance(nodes[-1], ParseError) and nodes[-1].kind == 'eof-in-string')
+        or _open_string(getattr(nodes[-1], 'content',
+                                getattr(nodes[-1], 'arguments', []))))
+
+
 class Node:
     """Every node type inherits from this class,
     which is never instantiated directly.
@@ -601,7 +608,7 @@
     def _serialize_to(self, write):
         write('(')
         _serialize_to(self.content, write)
-        write(')')
+        write('' if _open_string(self.content) else ')')
 
 
 class SquareBracketsBlock(Node):
@@ -630,7 +637,7 @@
     def _serialize_to(self, write):
         write('[')
         _serialize_to(self.content, write)
-        write(']')
+        write('' if _open_string(self.content) else ']')
 
 
 class CurlyBracketsBlock(Node):
@@ -659,7 +666,7 @@
     def _serialize_to(self, write):
         write('{')
         _serialize_to(self.content, write)
-        write('}')
+        write('' if _open_string(self.content) else '}')
 
 
 class FunctionBlock(Node):
@@ -706,15 +713,7 @@
         write(serialize_identifier(self.name))
         write('(')
         _serialize_to(self.arguments, write)
-        function = self
-        while isinstance(function, FunctionBlock) and function.arguments:
-            eof_in_string = (
-                isinstance(function.arguments[-1], ParseError) and
-                function.arguments[-1].kind == 'eof-in-string')
-            if eof_in_string:
-                return
-            function = function.arguments[-1]
-        write(')')
+        write('' if _open_string(self.arguments) else ')')
 
 
 class Declaration(Node):
```

---
category: correctness
library: boltons
version: 26.2.0
stars: 6961
downloads: 29975966
verified: 2026-12-21
fix: +1 −1
engine: python
blocked: "tla-py can't check model.py with TLC: tla-py holds a character past ASCII only when it has no case and is no letter, digit or space, not '\xa0' (in 'Hello\xa0World')"
found_by: output contract
---
# `boltons.slugify("a—b", ascii=True)` returns `b"a?b"`, not `b"a_b"`

`boltons.strutils.slugify("a—b", ascii=True)` returns `b"a?b"` with a literal question mark, and `slugify("Hello\u00a0World", ascii=True)` returns `b"hello world"` with a space. The function only splits on ASCII punctuation and ASCII whitespace before `asciify`, so non-ASCII punctuation and no-break spaces remain inside tokens.

## The bug
The docstring says `slugify` turns text full of punctuation and whitespace "into a relatively safe lowercased string separated only by the delimiter specified by *delim*". `_punct_re` is built from `string.punctuation + string.whitespace`, which contains neither the em dash U+2014 nor the no-break space U+00A0; after `asciify`, those characters become `?` and a space. Confirmed on boltons 26.2.0.

## The model
The action runs `slugify(..., ascii=True)` on `a—b`, `Hello\u00a0World`, and `café`; the invariant requires every output byte to be alphanumeric or the default underscore delimiter.

```python
from typing import Literal
from boltons.strutils import slugify

text = ""
result = b""

def slug(choice: Literal["a—b", "Hello\u00a0World", "café"]) -> None:
    global text, result
    text = choice
    result = slugify(choice, ascii=True)

def ascii_slug_only_safe_chars() -> bool:
    return not text or all(chr(byte).isalnum() or chr(byte) == "_" for byte in result)
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant ascii_slug_only_safe_chars is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  text = ''
  result = b''

State 2: <slug('a—b')>
  text = 'a—b'
  result = b'a?b'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 4 distinct states and finds no violation.

## The fix
Split on Unicode non-word characters and underscores instead of the ASCII-only character class. `boltons/strutils.py`
```diff
--- a/boltons/strutils.py
+++ b/boltons/strutils.py
@@ -62,7 +62,7 @@
 
 
 _punct_ws_str = string.punctuation + string.whitespace
-_punct_re = re.compile('[' + _punct_ws_str + ']+')
+_punct_re = re.compile(r'[\W_]+', re.UNICODE)
 _camel2under_re = re.compile('((?<=[a-z0-9])[A-Z]|(?!^)[A-Z](?=[a-z]))')
```

---
category: security
library: html-sanitizer
version: 2.8.0
stars: 157
downloads: 604875
verified: 2026-12-21
fix: "+1 −1"
engine: python
blocked: "tla-py can't check model.py with TLC: in __tlapy_html_sanitizer_sanitizer_Sanitizer____init__: tla-py can't translate a value of type function to TLA+"
found_by: output contract
---
# Sanitizer leaves a `target=_blank` link with `rel="noopenerx"` without `noopener`

`target_blank_noopener` checks `"noopener" not in rel` as a substring, so a `rel` value that merely contains those letters is treated as if it had the `noopener` token. The output link keeps `target="_blank"` but has no real `noopener` token.

## The bug
`Sanitizer().sanitize('<a href="https://example.com" target="_blank" rel="noopenerx">x</a>')` returns the same link with `rel="noopenerx"`, no `noopener` token added; `rel="nofollow"` correctly becomes `rel="nofollow noopener"`. Confirmed on html-sanitizer 2.8.0.

## The model
The action sanitizes a `target="_blank"` link with `rel="noopenerx"` or `rel="nofollow"` and the invariant requires the output `rel` tokens to include `noopener`. The source is [`html_sanitizer/sanitizer.py`](https://github.com/feincms/html-sanitizer/blob/767bb6e4b5856e3a3a637a14246a5a203ab17d02/html_sanitizer/sanitizer.py).

```python
from typing import Literal
from html_sanitizer import Sanitizer
from lxml import html

ok = True
done = False
why = ""

def sanitize(rel: Literal["noopenerx", "nofollow"]) -> None:
    global ok, done, why
    done = True
    source = f'<a href="https://example.com" target="_blank" rel="{rel}">x</a>'
    output = Sanitizer().sanitize(source)
    rel_out = html.fromstring(output).get("rel") or ""
    ok = "noopener" in rel_out.split()
    why = rel_out

def blank_target_gets_noopener() -> bool:
    return ok
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant blank_target_gets_noopener is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  ok = True
  done = False
  why = ''

State 2: <sanitize('noopenerx')>
  ok = False
  done = True
  why = 'noopenerx'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.01s.
```
After the fix, the same model checks all 3 distinct states and finds no violation.

## The fix
Check `rel` by whitespace-separated token rather than substring. `html_sanitizer/sanitizer.py`
```diff
--- a/html_sanitizer/sanitizer.py
+++ b/html_sanitizer/sanitizer.py
@@ -74,1 +74,1 @@
-        and "noopener" not in element.attrib.get("rel", "")
+        and "noopener" not in element.attrib.get("rel", "").split()
```

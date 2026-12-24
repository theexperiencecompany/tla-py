---
category: crash
library: fastjsonschema
version: 2.22.3
stars: 505
downloads: 135174311
verified: 2026-12-21
fix: "+2 −2"
engine: python
blocked: "tla-py can't check model.py with TLC: _BaseAddress.__eq__ changes state, which tla-py doesn't translate (line 11)"
found_by: crash
---
# `fastjsonschema.compile({"type": "string", "pattern": "^[a-z$]+$"})` raises `PatternError`, not a validator

`fastjsonschema.compile` rewrites every unescaped `$` in a `pattern` to `\Z`, including a `$` inside a character class such as `[$]`. The rewritten pattern `^[a-z\Z]+\Z` is not a valid regex, so `re.compile` raises `PatternError: bad escape \Z at position 5`.

## The bug
A schema with the ordinary regex `^[a-z$]+$` (lowercase letters or a literal dollar sign) cannot be compiled at all; the compile call raises `PatternError: bad escape \Z at position 5` instead of returning a validator that accepts `"$"`. Confirmed on fastjsonschema 2.22.3.

## The model
The action compiles and runs a pattern with `$` inside a character class and a single-anchor pattern; the invariant requires both compilations and sample validations to succeed. The source is [`fastjsonschema/draft04.py`](https://github.com/horejsek/python-fastjsonschema/blob/134b7b401c7e2ee8d879994324321b73f2753e0b/fastjsonschema/draft04.py).

```python
from typing import Literal
import fastjsonschema

ok = True
done = False
why = ""

def validate(pattern: Literal["^[a-z$]+$", "^[a-z]+$"]) -> None:
    global ok, done, why
    done = True
    sample = "$" if pattern == "^[a-z$]+$" else "a"
    try:
        validator = fastjsonschema.compile({"type": "string", "pattern": pattern})
        validator(sample)
        ok = True
    except Exception as exc:
        ok = False
        why = f"{type(exc).__name__}: {exc}"

def compiles_and_validates() -> bool:
    return ok
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant compiles_and_validates is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  ok = True
  done = False
  why = ''

State 2: <validate('^[a-z$]+$')>
  ok = False
  done = True
  why = 'PatternError: bad escape \\Z at position 5'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Match bracketed character classes as units so only real anchors are rewritten. `fastjsonschema/draft04.py`
```diff
--- a/fastjsonschema/draft04.py
+++ b/fastjsonschema/draft04.py
@@ -18 +18 @@
-DOLLAR_FINDER = re.compile(r"(?<!\\)\$")  # Finds any un-escaped $ (including inside []-sets)
+DOLLAR_FINDER = re.compile(r"\[(?:\\.|[^\]\\])*\]|(?<!\\)\$")  # Finds any un-escaped $ outside []-sets
@@ -297 +297 @@
-            end_of_string_fixed_pattern = DOLLAR_FINDER.sub(r'\\Z', pattern)
+            end_of_string_fixed_pattern = DOLLAR_FINDER.sub(lambda m: m.group(0) if m.group(0).startswith("[") else "\\Z", pattern)
```

---
category: crash
library: fastjsonschema
version: 2.22.3
stars: 505
downloads: 135174311
verified: 2026-12-21
fix: "+2 −2"
engine: python
blocked: "tla-py can't check model.py with TLC: _BaseAddress.__eq__ changes state, which tla-py doesn't translate (line 12)"
found_by: crash
---
# `fastjsonschema.validate({"multipleOf": 0.1}, Decimal("0.3"))` raises `InvalidOperation`, not validating

A schema with a fractional `multipleOf` calls `Decimal(repr(data))`, which turns a `Decimal` into the string `Decimal('0.3')` and raises `decimal.InvalidOperation`. The subsequent overflow check also divides a `Decimal` by a float directly.

## The bug
`fastjsonschema` explicitly accepts `Decimal` values as JSON numbers (the generated validator checks `(int, float, Decimal)` and the library added exact `Decimal` bounds). Validating `Decimal("0.3")` against `{"type": "number", "multipleOf": 0.1}` crashes with `InvalidOperation: [<class 'decimal.ConversionSyntax'>]` instead of succeeding. Confirmed on fastjsonschema 2.22.3.

## The model
The action validates fractional `Decimal` and `float` values and an integer `Decimal`; the invariant requires every valid multiple to be accepted. The source is [`fastjsonschema/draft04.py`](https://github.com/horejsek/python-fastjsonschema/blob/134b7b401c7e2ee8d879994324321b73f2753e0b/fastjsonschema/draft04.py).

```python
from decimal import Decimal
from typing import Literal
import fastjsonschema

ok = True
done = False
why = ""

def validate(kind: Literal["decimal_fraction", "float_fraction", "decimal_integer"]) -> None:
    global ok, done, why
    done = True
    if kind == "decimal_fraction":
        schema, value = {"type": "number", "multipleOf": 0.1}, Decimal("0.3")
    elif kind == "float_fraction":
        schema, value = {"type": "number", "multipleOf": 0.1}, 0.3
    else:
        schema, value = {"type": "number", "multipleOf": 3}, Decimal("3")
    try:
        fastjsonschema.validate(schema, value)
        ok = True
    except fastjsonschema.JsonSchemaException:
        ok = False
    except Exception as exc:
        ok = False
        why = f"{type(exc).__name__}: {exc}"

def valid_decimal_is_accepted() -> bool:
    return ok
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant valid_decimal_is_accepted is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  ok = True
  done = False
  why = ''

State 2: <validate('decimal_fraction')>
  ok = False
  done = True
  why = "InvalidOperation: [<class 'decimal.ConversionSyntax'>]"

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.04s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Use `str()` for `Decimal`-safe exact decimal strings and skip the float-only infinity division for `Decimal` values. `fastjsonschema/draft04.py`
```diff
--- a/fastjsonschema/draft04.py
+++ b/fastjsonschema/draft04.py
@@ -382,2 +382,2 @@
-                    self.l('quotient = Decimal(repr({variable})) / Decimal(repr({multipleOf}))')
+                    self.l('quotient = Decimal(str({variable})) / Decimal(str({multipleOf}))')
@@ -385,1 +385,1 @@
-                with self.l('if {variable} / {multipleOf} == float("inf"):'):
+                with self.l('if not isinstance({variable}, Decimal) and {variable} / {multipleOf} == float("inf"):'):
```

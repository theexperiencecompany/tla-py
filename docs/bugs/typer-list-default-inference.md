---
category: correctness
library: typer
version: 0.29.5
stars: 20610
downloads: 326560647
verified: 2026-12-21
fix: +4 −0
engine: python
blocked: "tla-py can't check model.py with TLC: _PathParents.__getitem__ changes state, which tla-py doesn't translate (line 31)"
found_by: default type inference contract
---
# Typer infers a list default `[1, 2]` as `int` and rejects its own default

An unannotated command `def main(values=[1, 2])` is given an `int` annotation by Typer, so running it with no arguments fails with `Invalid value for '--values': Input should be a valid integer`. A list default `[]` is inferred as `str`, so the default is passed as the string `"[]"` instead of an empty list.

## The bug
Typer infers types for parameters without annotations from their default values; `infer_annotation_from_default` is documented as "Infer a normalized annotation from a default value." For a list with items it returns `type(default[0])`, and for an empty list it returns `str`, despite tuple defaults getting a tuple annotation. On typer 0.29.5, `values=[1, 2]` exits 2 with a validation error, while `values=[]` runs and prints the string `'[]'`.

## The model
The action runs three one-parameter apps with no arguments (integer list, empty list, string list defaults); the invariant requires exit code 0 and the default printed as the matching Python list.

```python
from typing import Literal
import typer
from typer.testing import CliRunner

kind_used = ""
output = ""
exit_code = 0

def run(kind: Literal["ints", "empty", "strings"]) -> None:
    global kind_used, output, exit_code
    kind_used = kind
    app = typer.Typer()
    if kind == "ints":
        @app.command()
        def main(values=[1, 2]):
            print(repr(values))
    elif kind == "empty":
        @app.command()
        def main(values=[]):
            print(repr(values))
    else:
        @app.command()
        def main(values=["a", "b"]):
            print(repr(values))
    result = CliRunner().invoke(app, [])
    exit_code = result.exit_code
    output = result.output.strip()

def default_is_accepted_list() -> bool:
    expected = {"ints": "[1, 2]", "empty": "[]", "strings": "['a', 'b']"}
    return not kind_used or (exit_code == 0 and output == expected[kind_used])
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant default_is_accepted_list is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  kind_used = ''
  output = ''
  exit_code = 0

State 2: <run('ints')>
  kind_used = 'ints'
  output = "Usage: main [OPTIONS]\nTry 'main --help' for help.\n╭─ Error ──────────────────────────────────────────────────────────────────────╮\n│ Invalid value for '--values': Input should be a valid integer                │\n╰──────────────────────────────────────────────────────────────────────────────╯"
  exit_code = 2

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.29s.
```
After the fix, the same model checks all 4 distinct states and finds no violation.

## The fix
Handle list defaults before the tuple/list fallback: return `list[str]` for an empty list and `list[type(first_item)]` otherwise. `typer/_param_types.py`
```diff
--- a/typer/_param_types.py
+++ b/typer/_param_types.py
@@ -67,6 +67,10 @@
     if isinstance(default, tuple) and len(default) > 0:
         if not isinstance(default[0], (tuple, list)):
             return tuple.__class_getitem__(tuple(map(type, default)))
+    if isinstance(default, list):
+        if not default:
+            return list[str]
+        return list[type(default[0])]
     if isinstance(default, (tuple, list)):
         if not default:
             return str
```

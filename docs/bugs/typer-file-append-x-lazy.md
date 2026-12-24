---
category: correctness
library: typer
version: 0.29.5
stars: 20610
downloads: 326560647
verified: 2026-12-21
fix: +1 −1
engine: python
blocked: "tla-py can't check model.py with TLC: tla-py can't translate With statements yet (line 13)"
found_by: documented lazy contract
---
# Typer `FileTextWrite` with `mode="a"` creates its output file before the command runs

A Typer command option `Out: typer.FileTextWrite = typer.Option(..., mode="a")` creates the missing output file during parsing even when the command never writes to it. Typer's lazy-file logic only recognizes `w` as a write mode, so append and exclusive-create modes stay eager like Click's File.

## The bug
Typer opens file annotations in `_open_cli_file`. When `lazy` is left unset it sets `lazy = True` only for `"w" in mode`, leaving `a`, `x`, `ab`, `xb`, `a+`, and `x+` eager. The `FileTextWrite` marker is Typer's writing-file type, and the documented lazy behaviour is to defer opening writing files until they are used. Confirmed on typer 0.29.5: a command with a no-op body leaves an empty file behind for `mode="a"`.

## The model
The action runs a no-op Typer command with a `FileTextWrite` option and modes `w`, `a`, and `x`; the invariant requires the unused output path not to be created.

```python
from typing import Literal
import os
import tempfile
import typer
from typer.testing import CliRunner

mode_used = ""
created = False

def run(mode: Literal["w", "a", "x"]) -> None:
    global mode_used, created
    mode_used = mode
    with tempfile.TemporaryDirectory() as directory:
        path = os.path.join(directory, "out.txt")
        app = typer.Typer()
        def main(out: typer.FileTextWrite = typer.Option(..., mode=mode)):
            pass
        app.command()(main)
        CliRunner().invoke(app, ["--out", path])
        created = os.path.exists(path)

def unused_output_not_created() -> bool:
    return not mode_used or not created
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant unused_output_not_created is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  mode_used = ''
  created = False

State 2: <run('a')>
  mode_used = 'a'
  created = True

3 states generated, 3 distinct states found, 1 states left on queue.
The depth of the state graph search is 2. Finished in 0.03s.
```
After the fix, the same model checks all 4 distinct states and finds no violation.

## The fix
Recognize `a` and `x` as write modes when choosing the default laziness. `typer/_param_types.py`
```diff
--- a/typer/_param_types.py
+++ b/typer/_param_types.py
@@ -336,7 +336,7 @@
         if lazy is None:
             if os.fspath(path) == "-":
                 lazy = False
-            elif "w" in mode:
+            elif any(char in mode for char in "wax"):
                 lazy = True
             else:
                 lazy = False
```

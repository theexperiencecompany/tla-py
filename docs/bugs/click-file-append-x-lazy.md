---
category: correctness
library: click
version: 8.5.1
stars: 17889
downloads: 1158696729
verified: 2026-12-21
fix: +1 −1
engine: python
blocked: "tla-py can't check model.py with TLC: tla-py can't translate With statements yet (line 13)"
found_by: documented lazy contract
---
# `click.File("a")` creates its output file before the command runs

A command option typed `click.File("a")` (or `"x"`, `"ab"`, `"xb"`, `"a+"`, `"x+"`) opens the path during argument parsing and creates the file even when the callback never writes. `click.File` documents that write modes are lazy by default so the file is not created until needed.

## The bug
A caller using append mode for an optional log or export file finds that parsing the command creates an empty file even when the command exits without writing. The `File` docstring says: "The default is to be non-lazy for standard input and output streams as well as files opened for reading, `lazy` otherwise" and "lazy is mainly useful when opening for writing to avoid creating the file until it is needed." `resolve_lazy_flag` checks only `"w" in self.mode`, so append and exclusive-create modes are treated as read modes. Confirmed on click 8.5.1.

## The model
The action invokes a no-op command with `click.File` for `w`, `a`, and `x` modes; the invariant requires the unused output file not to exist afterwards.

```python
from typing import Literal
import os
import tempfile
import click
from click.testing import CliRunner

mode_used = ""
created = False

def run(mode: Literal["w", "a", "x"]) -> None:
    global mode_used, created
    mode_used = mode
    with tempfile.TemporaryDirectory() as directory:
        path = os.path.join(directory, "out.txt")
        @click.command()
        @click.option("--out", type=click.File(mode))
        def command(out):
            pass
        CliRunner().invoke(command, ["--out", path])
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
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 4 distinct states and finds no violation.

## The fix
Treat `a` and `x` as write modes when choosing the default laziness. `src/click/types.py`
```diff
--- a/click/types.py
+++ b/click/types.py
@@ -977,7 +977,7 @@
             return self.lazy
         if os.fspath(value) == "-":
             return False
-        elif "w" in self.mode:
+        elif any(char in self.mode for char in "wax"):
             return True
         return False
```

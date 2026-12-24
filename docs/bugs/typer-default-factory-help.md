---
category: correctness
library: typer
version: 0.29.5
stars: 20610
downloads: 326560647
verified: 2026-12-21
fix: +1 −1
engine: python
blocked: "tla-py can't check model.py with TLC: tla-py can't translate a value of type DefaultPlaceholder to TLA+"
found_by: help output contract
---
# `typer.Option(default_factory=list, show_default=True)` prints `[default: <class 'list'>]` in `--help`

Typer renders the help default for `typer.Option(default_factory=list, show_default=True)` as the class repr `<class 'list'>` instead of its `(dynamic)` placeholder. A lambda factory in the same option prints `(dynamic)`, because Typer only checks for functions rather than for callables.

## The bug
A CLI author using `default_factory=list` with `show_default=True` gets misleading help: the option line ends `[default: <class 'list'>]`. Typer's `_get_default_string` already has a `(dynamic)` display for callable defaults and applies it to lambdas via `inspect.isfunction`, but class factories such as `list` are callable without being functions and fall through to `str(default_value)`. Confirmed on typer 0.29.5.

## The model
The action renders `--help` for options with `default_factory=list`, `default_factory=lambda: [1]`, and a plain list default; the invariant requires the two factories to display `[default: (dynamic)]` and the plain default to display its value.

```python
from typing import Literal
from typing import List
import typer
from typer.testing import CliRunner

kind = ""
output = ""

def help_for(choice: Literal["factory_list", "factory_lambda", "plain_default"]) -> None:
    global kind, output
    kind = choice
    app = typer.Typer()
    if choice == "factory_list":
        def main(x: List[int] = typer.Option(default_factory=list, show_default=True)):
            pass
    elif choice == "factory_lambda":
        def main(x: List[int] = typer.Option(default_factory=lambda: [1], show_default=True)):
            pass
    else:
        def main(x: List[int] = typer.Option(default=[1], show_default=True)):
            pass
    app.command()(main)
    output = CliRunner().invoke(app, ["--help"]).output

def factory_shown_dynamic() -> bool:
    if kind == "factory_list":
        return "[default: (dynamic)]" in output
    if kind == "factory_lambda":
        return "[default: (dynamic)]" in output
    return not kind or "[default: 1]" in output
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant factory_shown_dynamic is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  kind = ''
  output = ''

State 2: <help_for('factory_list')>
  kind = 'factory_list'
  output = "                                                                                \n Usage: main [OPTIONS]                                                          \n                                                                                \n╭─ Options ────────────────────────────────────────────────────────────────────╮\n│ --x                         <list[int]>  [default: <class 'list'>]           │\n│ --install-completion        <bool>       Install completion for the current  │\n│                                          shell.                              │\n│ --show-completion           <bool>       Show completion for the current     │\n│                                          shell, to copy it or customize the  │\n│                                          installation.                       │\n│ --help                      <bool>       Show this message and exit.         │\n╰──────────────────────────────────────────────────────────────────────────────╯\n\n"

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.03s.
```
After the fix, the same model checks all 4 distinct states and finds no violation.

## The fix
Use `callable(default_value)` so all callable defaults receive the `(dynamic)` placeholder. `typer/core.py`
```diff
--- a/typer/core.py
+++ b/typer/core.py
@@ -256,7 +256,7 @@
             default_string = ", ".join(parts)
     elif isinstance(default_value, Enum):
         default_string = str(default_value.value)
-    elif inspect.isfunction(default_value):
+    elif callable(default_value):
         default_string = _("(dynamic)")
     elif isinstance(obj, TyperOption) and obj.is_bool_flag and obj.secondary_opts:
         # For boolean flags that have distinct True/False opts,
```

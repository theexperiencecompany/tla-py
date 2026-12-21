# Python API

Use the API to run tla-py from your own scripts and tools: compile a model, check it, and read the result as Python objects instead of text. The six main functions are `compile`, `check`, `prove`, `parse_module`, `parse_config` and `format_value`. They follow [TLA-ts's API](https://github.com/aidenybai/tla-ts), in Python's style.

## A script that compiles and checks

Here is a counter that has no upper limit, and a rule that it stays below 3:

```python
# counter.py
count = 0


def increment() -> None:
    global count
    count += 1


def small() -> bool:
    return count < 3
```

This script compiles it, checks it, and prints the steps that break `small`:

```python
from tla_py import check, compile, format_value

spec = compile("counter.py")
result = check(spec)

print(result.status)
print(result.violation.name)
for step in result.violation.trace:
    print(step.action, format_value(step.state["count"]))
print(result.generated_states, result.distinct_states, result.depth)
```

```text
invariant-violation
small
None 0
increment 1
increment 2
increment 3
4 4 4
```

The first step of a trace is the initial state, so its `action` is `None`.

`check` runs TLC on the translation only. The command line `tla-py counter.py` does more: it replays TLC's trace on your real Python and double-checks TLC's answer by running the Python. Use the command line when you want that guarantee.

## `compile`

`compile(path, *, is_strict_throws=False, should_check_deadlock=False, max_states=1_000_000, max_tasks=2)` loads a Python model and translates it to TLA+. It returns a `Spec`:

| `Spec` field | What it holds |
| --- | --- |
| `name` | The TLA+ module's name, `TlaPyModel` |
| `module` | The TLA+ module's text |
| `config` | The TLC configuration's text |
| `modules` | The other modules it needs, by name (`PyRuntime`) |
| `state_names` | The model's state variables |

It raises `TranslationError` when the model uses Python tla-py can't translate.

## `check`

`check(source, config=None, **options)` model checks a TLA+ module with TLC and returns a `CheckResult`.

`source` is a module's text, a path to a `.tla` file (the modules it `EXTENDS` are found in its folder), or a `Spec` from `compile`. `config` is a configuration's text or a `ModelConfig`; for a path it defaults to the `.cfg` next to the file, and for a `Spec` to the configuration it carries.

| Option | Meaning |
| --- | --- |
| `workers` | TLC's worker threads (default 1) |
| `is_continued` | TLC's `-continue`: keep searching after a violation |
| `liveness_check` | TLC's `-lncheck`: `"default"`, `"final"` or `"off"` |
| `max_set_size` | TLC's `-maxSetSize` |
| `is_view_printed` | TLC's `-view` |
| `is_lazy_value_expanded` | `False` for TLC's `-terse` |
| `fingerprint_polynomial` | TLC's `-fp` |
| `coverage` | TLC's `-coverage`, in minutes |
| `options` | Any other TLC options, as on the command line: `options=["-simulate", "num=10"]` |
| `on_print` | Called with each line TLC prints |

| `CheckResult` field | What it holds |
| --- | --- |
| `status` | A `CheckStatus`: `success`, `assumption-violation`, `invariant-violation`, `property-violation`, `liveness-violation`, `deadlock` or `error` |
| `violation` | The `Violation`, or `None` |
| `failure` | TLC's error message when the status is `error`, else `None` |
| `generated_states`, `distinct_states`, `queued_states`, `depth` | TLC's counts |
| `exit_code`, `output` | TLC's exit code and everything it printed |

A `Violation` has a `name` (the rule broken; `None` for a deadlock), a `trace` and a `loop_start` (the index in the trace where a liveness counterexample's cycle starts). Each `TraceStep` has an `action` (`None` for the initial state), TLC's `label`, and the `state`: each variable's value. For a `Spec` from `compile`, the state holds your Python variables as Python values, and `action` is your function's name.

`check` raises `SpecError` when TLC can't read the module or the configuration.

## `prove`

`prove(source, *, workers=1, options=(), on_obligation=None)` checks the proofs of a TLA+ module with [TLAPM](cli.md#proofs-tla-py-tlapm) and returns a `ProveResult`. `source` is the module's text or a path to its `.tla` file. `options` are further tlapm options. `on_obligation` is called with each obligation once TLAPM has decided them all.

A `ProveResult` has `obligations`, `missing_proof_count`, `omitted_proof_count`, TLAPM's `exit_code` and its `output`. Each `Obligation` has an `id`, a `location` (`line:column:line:column`), its `text` when TLAPM printed it, and a `status`:

| `status` | Extra field |
| --- | --- |
| `proved` | `prover`, the backend that proved it |
| `trivial` | None |
| `failed` | `reason`, each backend's answer: `smt answered timeout, zenon answered false, isabelle answered false` |
| `undecided` | None: TLAPM stopped before deciding it |

## `parse_module` and `parse_config`

Use these to read a TLA+ spec and its configuration, change the configuration, and check it again.

`parse_module(source, *, search_path=())` parses a module with SANY, the official TLA+ parser, into a `Module`. `search_path` lists folders that hold the modules it `EXTENDS` beyond TLC's standard ones (for `TLAPS`, TLAPM's library folder). It returns its `name`, `extends`, `constants`, `variables`, `definitions` (each with a `name`, an `arity` and a `line`), `theorem_count`, `assumption_count` and `source`. It raises `TlaParseError` with SANY's message when the module doesn't parse.

`parse_config(source)` reads a TLC configuration into a `ModelConfig`: `init`, `next`, `specification`, `invariants`, `properties`, `constraints`, `action_constraints`, `postconditions`, `constants`, `substitutions`, `symmetry`, `view`, `alias` and `check_deadlock`. Change it and pass it to `check`; `to_text()` writes it back in TLC's syntax.

With this spec and configuration next to the script:

```text title="Counter.tla"
---- MODULE Counter ----
EXTENDS Naturals

CONSTANT Limit

VARIABLE count

Init == count = 0

Increment == count' = (count + 1) % Limit

Next == Increment

Small == count < 3
====
```

```text title="Counter.cfg"
INIT Init
NEXT Next
CONSTANT Limit = 3
INVARIANT Small
```

this script reads both, raises `Limit` to 4, and checks again:

```python
from pathlib import Path
from tla_py import check, parse_config, parse_module

print(parse_module(Path("Counter.tla").read_text()).name)
config = parse_config(Path("Counter.cfg").read_text())
print(config.invariants)
config.constants["Limit"] = 4
print(check(Path("Counter.tla"), config).status)
```

```text
Counter
['Small']
invariant-violation
```

## `format_value`

`format_value(value)` prints a value as TLA+ text: `True` as `TRUE`, a tuple or list as `<<...>>`, a set as `{...}`, a dict with name keys as a record `[a |-> 1]` and any other dict as a function `(1 :> "a")`. `parse_value(text)` reads TLA+ text back: sequences become tuples, sets frozensets, records and functions `Function` (a mapping that can sit in a set), and model values `ModelValue`.

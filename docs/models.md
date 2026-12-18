# Writing models

A model is an ordinary Python module. tla-py reads three things from it.

## State

Module-level data is state. One assignment of values to all of it is one state.

```python
balance = 0                      # starts at 0
holder: Literal["a", "b"] | None  # declared with no value: starts at every value of its type
```

## Actions

A public function that changes state is an action. tla-py calls it with every value of its parameters' types, from every reachable state.

- A call that changes nothing, such as one stopped by an early `return`, is not a step. That is how a guard says when an action can run.
- An exception the module raises itself ends the call without a step. An interpreter error (`KeyError`, `TypeError`, …) fails the check. `--strict-throws` fails on both.
- `@tla.max_calls(n)` bounds how often an action runs in one behaviour.

## Rules

A public function with no parameters that changes nothing is a rule, checked in every state:

- returning a `bool`, it is an **invariant**: it must return `True`;
- returning anything else, it is a **check**: it must not raise an interpreter error.

```python
def counts_every_deposit() -> bool:
    return not (done["alice"] and done["bob"]) or balance == 2
```

The rule is the part only you can write: the code says how state changes, never what correct means. Write it in one plain sentence first, then as code.

## Values each type gets

| Type | Values |
| --- | --- |
| `bool` | `False`, `True` |
| `int` | -3 to 3 |
| `str` | `""`, `"a"`, `"b"` |
| `Literal[...]` | each literal |
| `list[T]`, `tuple[T, ...]` | every sequence of `T` up to 3 long |
| `set[T]`, `dict[K, V]` | every subset or mapping with up to 3 keys |
| `tuple[A, B]`, `TypedDict`, dataclass, `Enum`, `X \| None` | every combination |

A pass means no rule broke within these values. Put boundary values into the types as literals.

## Good models

- **Narrow inputs to what real callers pass.** A violation on an input nobody sends is noise. `Literal[0, 5, 100]` reaches boundaries `int` doesn't.
- **Model failures and retries,** not just the happy path. Most real bugs are a claim, lock or flag left behind when a later step fails.
- **Prove the rule can fail.** Break the code on purpose; the check must go red. A rule that can't fail checks nothing.
- **Keep the state space small.** Every extra value multiplies the states. Bound loops and queues with guards.

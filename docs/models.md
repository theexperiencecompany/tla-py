# Writing models

A model is a normal Python file. tla-py looks for three things in it.

## 1. State: your module's variables

```python
balance = 0
```

Every variable at the top of the file is part of the state. If you give one a type but no value, tla-py tries every value of that type as a starting point:

```python
holder: Literal["alice", "bob"] | None   # starts as "alice", "bob" and None
```

## 2. Actions: functions that change state

```python
def withdraw(amount: Literal[1, 2]) -> None:
    global balance
    if balance < amount:
        return            # nothing happens: not a step
    balance -= amount
```

tla-py calls every public function that changes state, with every value its arguments can take, in every order.

- If a call changes nothing (like the early `return` above), it doesn't count as a step. That's how you say *when* something is allowed.
- If your code raises its own exception, the call is simply refused. If Python itself raises one (`KeyError`, `TypeError`, …), that's a bug and the check fails.

## 3. Rules: what must always be true

```python
def never_overdrawn() -> bool:
    return balance >= 0
```

A public function with no arguments that only reads state is a rule. tla-py checks it after every single step. If it ever returns `False`, you get the steps that led there.

A rule that returns something other than `True`/`False` is checked differently: it just must not crash.

!!! tip "The rule is the part only you can write"
    Your code says *how* things change. It never says what *correct* means. Write the rule as one plain sentence first ("the balance never goes negative"), then as code.

## Which values tla-py tries

| Type | Values tried |
| --- | --- |
| `bool` | `False`, `True` |
| `int` | -3 to 3 |
| `str` | `""`, `"a"`, `"b"` |
| `Literal[...]` | exactly the values you list |
| `list[T]`, `tuple[T, ...]` | every list of `T` up to 3 long |
| `set[T]`, `dict[K, V]` | every set or dict with up to 3 keys |
| `tuple[A, B]`, `TypedDict`, dataclass, `Enum`, `X \| None` | every combination |

A pass means nothing broke **for these values**. If your code has an important boundary (a limit of 100, a cap of 3), put it in a `Literal`: `Literal[99, 100, 101]`.

## Tips

- **Use realistic inputs.** If a failure needs an input no real caller sends, it isn't a real bug. `Literal` keeps inputs realistic.
- **Include failures and retries.** Most real bugs happen when something fails halfway and is retried.
- **Make sure your rule can fail.** Break your code on purpose and check that tla-py catches it.
- **Keep it small.** Every extra value multiplies the work. Two users and three amounts usually find the bug.

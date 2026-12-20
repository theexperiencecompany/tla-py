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
| `tuple[A, B]`, `Enum`, `X \| None` | every combination |
| dataclass, Pydantic model, attrs class, `TypedDict`, `NamedTuple` | every combination of field values the class accepts |
| `*args: T`, `**kwargs: T` | every tuple of `T` up to 3 long; every dict of `T` under keys `a`, `b` |

A record is built through its own class, so a validator that rejects a combination removes it. Limits on a field (`Field(ge=0, le=10)`, `min_length`, `pattern`, `Annotated[int, Ge(0)]`) narrow its values and add the values at each edge: `Field(ge=0, le=10)` tries 0, 1, 2, 3, 9 and 10. A field with a default is also tried left out.

A pass means nothing broke **for these values**. If your code has an important boundary (a limit of 100, a cap of 3), put it in a `Literal`: `Literal[99, 100, 101]`.

## Built-in and library calls

Your functions can call Python's built-ins and common library functions. tla-py translates each one to TLA+ that does exactly what CPython does, including the exception it raises for a bad argument.

- **Strings:** `strip`, `split`, `join`, `replace`, `startswith`, `find`, `lower`, `format` and the other `str` methods, indexing, slices, `in`, ordering, f-strings with format specs (`f"{n:>5,}"`), `str()`, `repr()`, `int()`.
- **Lists, dicts and sets:** their methods, slices, `sort` and `sorted` with `key=` and `reverse=`, `min` and `max` with `key=` and `default=`, `dict(...)`, starred unpacking (`first, *rest = items`), and `enumerate`, `zip` and `reversed` where a loop or a call uses them up at once.
- **Numbers:** `divmod`, `pow`, `round`, bitwise operators, `math.floor`, `math.ceil`, `math.gcd`; `isinstance` against built-in types.
- **`json.dumps`** of plain data, with `sort_keys` and `separators`.
- **Logging and metrics:** `logger.info(...)` on a `logging` or `loguru` logger, and Prometheus `Counter`, `Gauge` and `Histogram` calls. They run their arguments and change nothing your checks read, so they are not state.

Functions and classes your model imports from the standard library or an installed package are translated from their own source, and so is what they call: `posixpath.normpath`, `textwrap.dedent` or a package's parser class is checked by TLC like your own code. A library function written in C is translated from the pure-Python version its module keeps as a fallback, when it has one. Strings may hold any ASCII character, control characters included, and characters past ASCII that work like punctuation (U+FFFD); `bytes` hold bytes below 128. A generator works where it is used up at once: a `for` loop, a comprehension, `list(...)`, `''.join(...)`. A regular expression your code builds while it runs (`re.sub("^" + prefix, "", text)`) works for the common constructs; any other stops the check with the reason.

A call tla-py can't match exactly stops the translation and names the line; one whose result depends on something Python doesn't fix, such as a set's iteration order, stops the check with the reason when it happens.

If your project has its own logging helper, declare which of its methods change nothing a check reads, in `pyproject.toml`:

```toml
[tool.tla-py.no-effect]
"myapp.logs.EventLogger" = ["info", "warning", "set"]
```

Each listed method must return `None`, never raise, and write nothing your functions read. tla-py trusts this declaration; it can't prove it.

## Tips

- **Use realistic inputs.** If a failure needs an input no real caller sends, it isn't a real bug. `Literal` keeps inputs realistic.
- **Include failures and retries.** Most real bugs happen when something fails halfway and is retried.
- **Make sure your rule can fail.** Break your code on purpose and check that tla-py catches it.
- **Keep it small.** Every extra value multiplies the work. Two users and three amounts usually find the bug.

## Decorated functions and objects

A decorated function is called through what its decorator leaves: a pass-through wrapper or the function itself is checked fully; a cache's function is called directly (a stale cached result isn't modelled); a wrapper with its own code is checked by running it; a tool object that holds a function (`.func`) has that function checked. `--explain` says which applies.

Objects are state, as in Python: two names for one object see each other's changes. Classes, dataclasses, Pydantic models, Enums, methods, properties, `isinstance` and `is` work in both engines. A Pydantic model is a parameter or state; creating one inside the checked code isn't translated yet, nor are objects in async models.


# Writing models

A model is the Python file you give tla-py. It is plain Python, with no special syntax. This page shows how tla-py reads one, so you can write your own and trust what a pass means.

## A complete model

```python
# account.py
from typing import Literal

balance = 3


def withdraw(amount: Literal[1, 2]) -> None:
    global balance
    if balance < amount:
        return            # not enough money: nothing happens
    balance -= amount


def deposit(amount: Literal[1, 2]) -> None:
    global balance
    if balance + amount > 3:
        return            # cap the balance so the search ends
    balance += amount


def never_overdrawn() -> bool:
    return balance >= 0
```

```text
$ tla-py account.py
Checking account.py: 1 state variables, 2 actions, 1 invariants and checks, 1 initial states.
Model checking completed. No error has been found.
11 states generated, 4 distinct states found, 0 states left on queue.
…
```

Change the guard in `withdraw` to `if balance < 1:` and the run fails after two calls of `withdraw(2)`, with `balance = -1`.

tla-py looks for three things in the file: state, actions and rules.

## State: the variables at the top of the file

Every variable at the top of the file is part of the state. A state is one set of values for all of them.

If you give a variable a type but no value, tla-py starts once from each value of that type:

```python
holder: Literal["alice", "bob"] | None   # starts as "alice", "bob" and None
```

### State in objects and other files

State can live in an object, and an object's method can be an action:

```python
# tickets.py
import asyncio


class TicketService:
    def __init__(self) -> None:
        self.tickets = 1
        self.sold = 0

    async def buy(self) -> None:
        if self.tickets > 0:
            await asyncio.sleep(0)
            self.tickets -= 1
            self.sold += 1


service = TicketService()
buy = service.buy                  # the action


def never_oversold() -> bool:      # the rule
    return service.sold <= 1
```

```text
$ tla-py tickets.py
…
State 5: <buy() resumes [task 2]>
  service = TicketService(tickets=-1, sold=2)
```

State can also live in another file of your project. When your model's calls change a global or an object there, tla-py tracks it and prints what it found, such as `tla-py tracks app.counter as state`. Installed libraries are left out; declare theirs with [`tla.state(...)`](async-and-real-code.md#what-you-can-tell-tla-py).

## Actions: functions that change the state

tla-py calls every public function that changes the state, with every value its arguments can take, in every order. These functions are the actions.

- A call that changes nothing, like the early `return` in `withdraw`, doesn't count as a step. That's how you say *when* an action is allowed.
- If your code raises its own exception, or calls `sys.exit()`, the call is refused, as if it never happened. An `async` call keeps what it changed before that point, because other calls may have seen it. `--strict-throws` reports these too.
- If Python itself raises one (`KeyError`, `TypeError`, …), that's a bug and the check fails.

## Rules: what must always be true

A public function with no arguments that only reads the state is a rule. tla-py checks it after every step. If it ever returns `False`, you get the steps that led there. TLA+ calls such a rule an invariant.

A rule that returns something other than `True` or `False` is a check: it only has to run without crashing.

!!! tip "The rule is the part only you can write"
    Your code says *how* things change. It never says what *correct* means. Write the rule as one plain sentence first ("the balance never goes negative"), then as code.

For rules about the future, such as "every job eventually finishes", see [Properties](properties.md).

### Saying which is which

tla-py goes by a function's shape, and most files need nothing more. When a helper looks like a rule, mark the real ones:

```python
import tla_py as tla


def sold_out() -> bool:            # a helper: not checked, because the file marks its rules
    return tickets == 0


@tla.invariant
def never_oversold() -> bool:
    return sold <= 1
```

A file that marks one function `@tla.invariant` has only the invariants it marks. `@tla.action` does the same for actions.

An invariant only reads state. When a function takes no parameters and returns `bool` but writes state or is `async`, tla-py names it and says it isn't checked as an invariant. If that leaves the file no rules, the run stops with exit code 3 instead of reporting success. Mark such a function `@tla.action` when it is one, like a `try_lock() -> bool`.

## Inputs without type hints

When a parameter has no type hint, tla-py works out what it takes: from the docstring, its default, `isinstance` checks, the hints of the functions it is passed to, and what the code does with it. It tries that input, learns from how the call fails, and tries again. A function no input suits is left out by name.

A guess can be wrong, so it never decides the verdict. tla-py first checks what your type hints cover, and that alone sets the exit code. Then it adds the guessed inputs and lists what they lead to:

```text
Worth a look: tla-py also called 1 more, whose inputs it worked out from the code. These don't fail the check, as a guess may be wrong.
  IndexError: string index out of range at model.py:13
    after last({'kind': '', 'items': ''})
    if row takes a dict with 'kind', 'items', going by how the code uses it
```

A file where everything is guessed exits with 3, like one that couldn't be checked. Add a type hint to make a function part of the verdict. Guessed calls never write files, use the network or start a process.

## Inputs from your tests

Your tests already make the objects and values that no type hint describes. `--tests` runs them once with pytest and uses what they pass:

```shell
tla-py shop/cart.py --tests tests/test_cart.py
```

```text
Ran 12 tests to see what they call the code with.
Worth a look: tla-py also called 4 of Cart with what the tests pass, varied. These don't fail the check, as no rule or test says they may not happen.
  IndexError: list index out of range at cart.py:9
    after Cart.take(), then Cart.newest()
```

- **What it takes from them:** the arguments of every call that returned, and the objects your methods were called on. A call that raised was a test of the error, so it is left out.
- **What it tries:** those calls in other orders, and with small changes that keep each value's type: `"rgb(1, 2, 3)"` also becomes `"rgb()"`. A change is kept when it runs a line no other call ran, or fails in a new way.
- **What decides the verdict:** only the rules you marked with `@tla.invariant`, since in a project's own code `is_open()` is an answer and not a promise. A crash that no rule forbids is listed under "Worth a look", once for each line that fails. Errors every caller expects are left out: one the code raises itself, a missing file, `pop` with nothing left, an index or a value the caller chose that can't be right.
- **Safety:** a call that would write a file, use the network or start a process is left out, even when a test made it. The tests themselves run as they always do.
- **Limits:** the code is checked by running the Python, not with TLC. An object that can't be copied, one holding an open socket say, is left out, and so is a function that no test calls and no type hint describes. The search for crashes in a file or class stops after 15 seconds, and says so. pytest must be installed beside tla-py. `--tests` can be given more than once, and takes anything pytest does: a folder, a file or one test.

If the file has async methods, tla-py then runs the tests again to see [what two of those calls do at once](async-and-real-code.md#races-found-from-your-tests-with-no-rule-written).

## Checking a class

tla-py checks a class as it is. It makes every object the constructor accepts, leaves out (and counts) any it can't copy and compare, then calls the public methods in every order:

```python
import asyncio

import tla_py as tla


class Tickets:
    def __init__(self) -> None:
        self.left = 1
        self.sold = 0

    async def buy(self) -> None:
        if self.left > 0:
            await asyncio.sleep(0)
            self.left -= 1
            self.sold += 1

    @tla.invariant
    def never_oversold(self) -> bool:
        return self.sold <= 1
```

- **When:** a file's classes are checked when it has no functions to check, when a method is marked `@tla.invariant` or `@tla.action`, or with `--crashes`. `--class NAME` checks one.
- **Methods:** every public one, or only those marked `@tla.action` when any is.
- **Rules:** only methods marked `@tla.invariant`, because `is_open()` is an answer and not a promise. With none, the run looks for calls that crash, and says so.
- **Values:** the constructor and the methods need type hints, like any function. A class with a typed constructor can also be the type of a parameter.
- **Safety:** tla-py leaves out, by name, a method that would write files, use the network, start a process or a thread, or not return within 2 seconds (Windows has no such timer). It can't stop writes to a file the module opened when it was imported. The same goes for a constructor.
- **Limits:** a class is checked by running the Python, and stops at 20,000 states unless `--max-states` says otherwise. State kept on the class itself, which every object shares, isn't tracked: a class whose calls change it is refused.

## Which values tla-py tries

tla-py can't try every possible `int` or `str`, so it tries a few values of each type:

| Type | Values tried |
| --- | --- |
| `bool` | `False`, `True` |
| `int` | -3 to 3 |
| `str` | `""`, `"a"`, `"b"` |
| `Literal[...]` | exactly the values you list |
| `list[T]`, `tuple[T, ...]` | every list of `T` up to 3 long |
| `set[T]`, `dict[K, V]` | every set or dict with up to 3 keys |
| `tuple[A, B]`, `Enum`, `X | None` | every combination |
| dataclass, Pydantic model, attrs class, `TypedDict`, `NamedTuple` | every combination of field values the class accepts |
| `*args: T`, `**kwargs: T` | every tuple of `T` up to 3 long; every dict of `T` under keys `a`, `b` |

[Python support](python-support.md) lists the rest (`float`, `datetime`, `UUID` and more).

A pass means nothing broke **for these values**. If your code has an important boundary, such as a limit of 100, put it in a `Literal`: `Literal[99, 100, 101]`.

A record (a dataclass, Pydantic model and so on) is built through its own class, so a validator that rejects a combination removes it. Limits on a field (`Field(ge=0, le=10)`, `min_length`, `pattern`, `Annotated[int, Ge(0)]`) narrow its values and add the values at each edge: `Field(ge=0, le=10)` tries 0, 1, 2, 3, 9 and 10. A field with a default is also tried left out.

## Tips

- **Use realistic inputs.** If a failure needs an input no real caller sends, it isn't a real bug. `Literal` keeps inputs realistic.
- **Include failures and retries.** Most real bugs happen when something fails halfway and is retried.
- **Make sure your rule can fail.** Break your code on purpose and check that tla-py catches it.
- **Keep it small.** Every extra value multiplies the work. Two users and three amounts usually find the bug.
- **Keep the state finite.** A counter that only grows never runs out of new states. Cap it, as `deposit` does above. Otherwise the search stops at `--max-states` (1,000,000 states by default) and reports that it didn't finish.

## Calling built-ins and libraries

Your functions can call Python's built-ins and common library functions. tla-py translates each one to TLA+ that does exactly what CPython does, including the exception it raises for a bad argument.

- **Strings:** `strip`, `split`, `join`, `replace`, `startswith`, `find`, `lower`, `format` and the other `str` methods, indexing, slices, `in`, ordering, f-strings with format specs (`f"{n:>5,}"`), `str()`, `repr()`, `int()`.
- **Lists, dicts and sets:** their methods, slices, `sort` and `sorted` with `key=` and `reverse=`, `min` and `max` with `key=` and `default=`, `dict(...)`, starred unpacking (`first, *rest = items`), and `enumerate`, `zip` and `reversed` where a loop or a call uses them up at once.
- **Numbers:** `divmod`, `pow`, `round`, bitwise operators, `math.floor`, `math.ceil`, `math.gcd`; `isinstance` against built-in types.
- **`json.dumps`** of plain data, with `sort_keys` and `separators`.
- **Logging and metrics:** `logger.info(...)` on a `logging` or `loguru` logger, and Prometheus `Counter`, `Gauge` and `Histogram` calls. They run their arguments but change nothing your rules read, so they are not state.

Functions and classes you import from the standard library or an installed package are translated from their own source, along with what they call. So `posixpath.normpath`, `textwrap.dedent` or a package's parser class is checked like your own code. [Python support](python-support.md) has the details and the limits.

When tla-py meets a call it can't match exactly, it stops and names the line. It never guesses. If a result depends on something Python leaves open, such as the order of a set with several items, the check stops with the reason when it happens. `--engine python` checks such code by running it directly instead.

### Your own logging helpers

If your project has its own logging helper, declare which of its methods change nothing a rule reads, in `pyproject.toml`:

```toml
[tool.tla-py.no-effect]
"myapp.logs.EventLogger" = ["info", "warning", "set"]
```

Each listed method must return `None`, never raise, and write nothing your functions read. tla-py trusts this declaration; it can't prove it.

## Decorated functions and objects

A decorated function is called through what its decorator leaves:

- a pass-through wrapper, or the function itself, is checked fully;
- a cached function is called directly, so a stale cached result isn't modelled;
- a wrapper with code of its own is checked by running it;
- a tool object that holds a function (`.func`) has that function checked.

`tla-py --explain file.py` says which applies to each function.

Objects are state, as in Python: two names for one object see each other's changes. Classes, dataclasses, Pydantic models, Enums, methods, properties, `isinstance` and `is` all work. Two things don't translate yet: creating a Pydantic model inside the checked code, and objects in a model with `async def` actions. Check those with `--engine python`.

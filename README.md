# tla-py

Formally verify Python with [TLA+](https://lamport.azurewebsites.net/tla/tla.html).

tla-py translates a Python module into a TLA+ spec and checks it with TLC, the official TLA+ model checker. It tries every action, with every argument, from every reachable state, and prints the shortest sequence of calls that breaks a rule you wrote down. It is a Python counterpart of [TLA-ts](https://github.com/aidenybai/tla-ts).

## How a module becomes a model

```python
# deposit.py: two clients read the balance, then write it back plus one
from typing import Literal

balance = 0
seen: dict[str, int | None] = {"alice": None, "bob": None}
done = {"alice": False, "bob": False}


def read(client: Literal["alice", "bob"]) -> None:
    if done[client] or seen[client] is not None:
        return
    seen[client] = balance


def write(client: Literal["alice", "bob"]) -> None:
    global balance
    value = seen[client]
    if value is None:
        return
    balance = value + 1
    seen[client] = None
    done[client] = True


def counts_every_deposit() -> bool:
    return not (done["alice"] and done["bob"]) or balance == 2
```

- Module-level data is state. A name declared with a type and no value starts at every value of that type.
- A public function that changes state is an action. tla-py calls it with every value of its parameters' types.
- A public function with no parameters that changes nothing is an invariant if it returns a bool (it must return `True` in every state) and a check otherwise (it must not raise an interpreter error).
- A call that changes nothing, such as one stopped by a guard's early `return`, is not a step.

```text
$ tla-py deposit.py
Error: Invariant counts_every_deposit is violated.
State 1: <Initial predicate>
State 2: <read('alice')>
State 3: <read('bob')>
State 4: <write('alice')>
State 5: <write('bob')>     balance = 1
```

## Async functions: every await is a place another call can run

```python
# lost_update.py: two increments read, wait, then write
import asyncio

count = 0
started = 0
finished = 0


async def increment() -> None:
    global count, started, finished
    if started == 2:
        return
    started += 1
    seen = count
    await asyncio.sleep(0)
    count = seen + 1
    finished += 1


def counts_every_increment() -> bool:
    return count == finished
```

```text
$ tla-py lost_update.py
Error: Invariant counts_every_increment is violated.
State 1: <Initial predicate>
State 2: <increment() [task 1]>
State 3: <increment() [task 2]>
State 4: <increment() resumes [task 1]>
State 5: <increment() resumes [task 2]>     count = 1, finished = 2
```

- An exported `async def` is an action that starts a call (a task) with every argument list. Up to `--max-tasks` tasks (default 2) are in flight at once, so two requests at the same time are explored.
- A task runs without interruption from one suspension to the next, as asyncio runs it. Between two of its steps any other in-flight task may run, a new call may start, or a sync action may run.
- A task suspends where Python's would: at `await asyncio.sleep(...)` (a pure yield point; time is not modelled) and at `async with lock:` while the lock is held. `await` on another `async def` in the module runs it like a call; its own suspensions are the task's suspensions.
- `asyncio.Lock()` at module level works as asyncio's does: `async with lock:` takes a free lock without suspending, otherwise the task queues and waits its turn (first come, first served), and the lock is released however the block exits, including by an exception or `return`.
- Invariants and checks hold in every state, including the states between a task's steps. A task's locals and where it is suspended are part of the state.
- An exception that escapes a task ends that task; what it wrote before stays written, as in Python. An interpreter error fails the check as it does for sync actions.
- Labels in a trace name the call and its task: `increment() [task 1]` starts it, `increment() resumes [task 1]` runs its next step.

Anything else a task awaits (I/O, other libraries' coroutines), `async for`, an `await` in a `finally:` block, and a task holding a list, dict or set that module state also holds across an await stop the check with the construct and line. Both engines explore the same interleavings: the direct engine replays each schedule on fresh coroutines (see `src/tla_py/tasks.py`).

## Values each type gets

| Type | Values |
| --- | --- |
| `bool` | `False`, `True` |
| `int` | -3 to 3 |
| `str` | `""`, `"a"`, `"b"` |
| `Literal[...]` | each literal |
| `list[T]`, `tuple[T, ...]` | every sequence of `T` up to 3 long |
| `set[T]`, `dict[K, V]` | every subset or mapping with up to 3 keys |
| `float`, `bytes`, `UUID`, `datetime`, `date`, `PurePath` | a few values each (`src/tla_py/domains.py`) |
| `tuple[A, B]`, `Enum`, `X \| None`, a bound or constrained `TypeVar` | every combination |
| dataclass, Pydantic v2 model, attrs class, `TypedDict`, `NamedTuple` | every combination of field values the class itself accepts |
| `*args: T`, `**kwargs: T` | every tuple of `T` up to 3 long; every dict of `T` under the keys `a`, `b` |

A record is built through its own class, so a Pydantic validator that rejects a combination removes it. A field with a default may also be left out; a `NotRequired` TypedDict key may be absent. Constraints on a field (`Field(ge=1, le=10)`, `Annotated[int, Ge(0)]`, `min_length`, `max_length`, `pattern`, `multiple_of`) narrow its values and add the values at each edge of a numeric range: `Field(ge=0, le=10)` gives 0, 1, 2, 3, 9 and 10. A field or parameter whose type can't be listed but has a default takes only its default, and tla-py says so. A record whose combinations pass 1,000,000 is refused with its widest field named; a record that contains itself is refused.

A pass means no rule broke within these values. Put boundary values into the types as literals.

## Decorated functions

tla-py calls a decorated function through what the decorator exposes, never by its name:

| The decorator leaves | tla-py calls | Translated to TLA+ |
| --- | --- | --- |
| the function itself, or a `functools.wraps` wrapper whose body is only `return f(*args, **kwargs)` | the decorated function | yes |
| a cache (`functools.cache`, `lru_cache`, anything with `cache_clear` and `__wrapped__`) | the function it caches: the cache is state tla-py doesn't track, so a stale cached result is not modelled | yes |
| a wrapper with code of its own (`__wrapped__` and more) | the wrapper, since its code is real behaviour | no: check it with `--engine python` |
| an object holding the function (`.func`, `.coroutine`, `.fn`, `.function`, `.callback`, such as an agent framework's tool) | the function it holds; the object's own way of calling it (`.invoke`) is not checked | yes |

`--explain` and a run print which of these applies to each function. A class, a constant or an imported function in `__all__` is listed under `not_functions` instead of as a function tla-py can't check.

## Objects

Classes, dataclasses, Pydantic models and Enum members work in both engines. An object is state: two names holding one object see each other's changes, as in Python. In TLA+ objects live in a heap that values refer to by id; after every step the heap is renumbered in the order a fixed walk of the state reaches its objects, and objects nothing reaches are dropped, so the state count matches the Python engine's, which numbers objects by the same walk.

- Attribute reads and writes, `+=` on attributes, `x.items.append(...)` and `x.table[k] = v` through attributes, class attributes, methods (dispatched on the receiver's class at run time, inheritance included), `@property` getters, `@staticmethod`, `isinstance`, `is` between objects, and `==` by identity or, for dataclasses and Pydantic models, by field.
- Constructing a class in the module runs its `__init__`, or the one `@dataclass` writes (defaults and `default_factory=list/dict/set/tuple` included). Setting a field of a frozen dataclass raises `FrozenInstanceError`. A Pydantic model is passed in as a parameter or held as state; constructing one in the code under check isn't translated, since its validation isn't modelled.
- A call that changes state (a function that writes module state, a method that sets attributes, a constructor) may sit inside an expression: tla-py moves it into a statement of its own after the operands Python evaluates first, so evaluation order is unchanged. Inside `and`/`or`, an if-expression arm, a comprehension or a while test it is refused, since Python runs it only sometimes.
- Keyword arguments in any order, defaults, keyword-only parameters, `*args` and `**kwargs` in a def, in both engines.

Lists, dicts and sets are still values in TLA+, not objects: code that changes a container in place through an attribute is translated only when every assignment to that attribute gives it a fresh container (a literal, `list(...)`, `.copy()`, a `default_factory`), and two places in the initial state holding one list are refused. A set of objects, a class with its own `__eq__`, `__hash__`, `__getattr__`, `__setattr__`, `__bool__`, `__len__`, `__iter__` or `__slots__`, `super()`, and objects in a model with async actions are not translated yet.

## Trusting the translation

Every run checks the model twice: TLC on the TLA+ translation, and a direct search that runs the real Python. If the two verdicts differ, tla-py reports its own bug and exits 4 instead of reporting a result. The test suite runs the same comparison on every example and on 200 randomly generated programs in CI.

Python that tla-py can't translate stops the run with the construct and line, never an approximation. Run `--engine python` to check such a module by running it directly.

## Install and run

```shell
pip install tla-python          # or: uv add --dev tla-python; needs Java 11+; the command is tla-py
tla-py model.py                 # first run downloads the pinned TLC (v1.8.0), checksum verified, into ~/.cache/tla-py
tla-py model.py --emit-tla out/          # keep the generated TLA+ and TLC's output
```

Options: `--strict-throws` (fail on errors the model raises itself), `--check-deadlock`, `--max-states N`, `--max-tasks N` (async calls in flight at once, default 2), `--engine python`, `--no-cross-check`.

Exit codes: 0 pass, 2 state bound reached, 3 can't translate, 4 the translation disagrees with Python, 5 TLC couldn't run (no Java), 11 deadlock, 12 invariant or check failed.

## Not supported yet

Temporal properties (`eventually`, fairness), task cancellation and timeouts, slices, string indexing and ordering, iterating sets, `*x` and `**x` in a call, objects in async models, and lists, dicts or sets shared between two names (tla-py refuses to translate code that changes a shared container in place).

## Development

```shell
uv run --group dev pytest -q
uv run python -m tests.fuzz.run 0 500 fuzz-out   # every non-"agree" line in fuzz-out/results.tsv is a bug
uv run python -m tests.fuzz.run 0 100 fuzz-async async   # async models; "refused" means both engines refused
uv run python -m tests.fuzz.run 0 100 fuzz-objects objects   # classes, dataclasses, Enums, keywords, decorators
```

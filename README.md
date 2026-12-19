# tla-py

Formally verify Python with [TLA+](https://lamport.azurewebsites.net/tla/tla.html).

tla-py translates a Python module into a TLA+ spec and checks it with TLC, the official TLA+ model checker. It tries every action, with every argument, from every reachable state, and prints the shortest sequence of calls that breaks a rule you wrote down. It is a Python counterpart of [TLA-ts](https://github.com/aidenybai/tla-ts).

**Docs:** https://theexperiencecompany.github.io/tla-py/ · **For AI agents:** [llms.txt](https://theexperiencecompany.github.io/tla-py/llms.txt), the whole tool on one page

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

Anything else a task awaits (undeclared I/O, other libraries' futures), `async for`, an `await` in a `finally:` block, and a task holding a list, dict or set that module state also holds across an await stop the check with the construct and line. Both engines explore the same interleavings: the direct engine replays each schedule on fresh coroutines (see `src/tla_py/tasks.py`).

## Real application code: I/O that interleaves and fails

Real code can't be translated to TLA+, so it is checked by running it: tla-py drives the real coroutines (the direct engine, `--engine python`, which tla-py picks by itself for these models) against in-memory stand-ins for Redis, databases and HTTP. TLC stays for models that translate. A model names which calls are the environment:

```python
# model.py: the real dispatch code, against fakeredis and an in-memory outbox
import fakeredis

import tla_py as tla

from app import dispatch as app          # unchanged application code
from tests.stand_ins import MemoryOutbox  # async enqueue() appends to .jobs

redis = fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)
outbox = MemoryOutbox()
tla.bind(app, redis=redis, outbox=outbox)  # point the code at the stand-ins, now and before every replay
tla.environment(redis, outbox)             # every command and every outbox call is I/O
in_flight = 0


@tla.max_calls(2)                          # the tool call is delivered at most twice
async def deliver() -> None:
    global in_flight
    in_flight += 1
    try:
        await app.dispatch("c1", "t1")     # SET dispatch:c1:t1 NX EX 600, then outbox.enqueue("t1")
    finally:
        in_flight -= 1


def claim_is_never_stranded() -> bool:
    claimed = tla.peek(redis.exists("dispatch:c1:t1"))
    return in_flight > 0 or not claimed or "t1" in outbox.jobs
```

```text
$ tla-py model.py
Error: Invariant claim_is_never_stranded is violated.
State 2: <deliver() [task 1]: waits on redis SET dispatch:c1:t1 1 NX EX 600>
State 3: <I/O answers [task 1]: redis SET dispatch:c1:t1 1 NX EX 600 raised TimeoutError (injected, after the call ran)>
  redis = {'dispatch:c1:t1': '1' (ttl 600s)}
State 4: <deliver() resumes [task 1]: the task ended with the injected TimeoutError>
Replay it: tla-py model.py --replay 'init 0; start deliver 0; settle 1 !2; resume 1'
```

- An awaited environment call is a request in flight. Answering it (`I/O answers`) is its own step: the stand-in runs the call, or the call fails. The task continuing with the answer is another step. So other tasks run between a write landing and its caller going on, and the requests of different tasks are answered in any order.
- When a request is answered it may instead fail, once per behaviour by default (`--max-faults N`, 0 turns faults off). Each target has default faults: `ConnectionError` before the call runs and `TimeoutError` after it ran (the server applied the write, the caller saw an error); a redis client gets redis-py's own two. `environment(..., faults=[MyError, tla.Fault(TimeoutError, after=True)])` names others.
- A declared call that returns a plain value (a sync method or function) doesn't suspend, but it can fail the same way. What the action wrote before the failure stays written.
- What `environment` takes: an object (its public methods; its attributes are state, `state=False` if not), a class (its methods, for every instance), a bound method, a module-level function (replaced in every module that holds it), or a `redis.asyncio` client on a fakeredis server (every command, pipelines and `WATCH`/`MULTI`/`EXEC` included; the server's contents are state). `awaitable=[...]` marks methods that return awaitables without being `async def`; `on_loop=True` runs a stand-in that waits on futures on an event loop.
- Stand-ins' contents are part of the state: they are keyed with the module state, shown in traces, and put back before every replay. To plug in another stand-in, implement the `StandIn` protocol in `src/tla_py/realcode.py` (`capture`, `restore`, `key`, `show`, `deadlines`, `key_object`, `owns`). In-memory state that lives in other modules is declared with `tla.state(obj)`, an object that never changes with `tla.opaque(obj)`.
- Time is logical (`tla.clock`): it stands still while code runs, and the checker advances it, as a step (`time passes to +600s`), to the next moment a stand-in changes by itself, such as a key expiring. `--max-clock-steps N` (default 1) bounds how often. While a step runs, `time.time()` reads this clock.
- `@tla.max_calls(n)` lets an action run at most n times in a behaviour, without a hand-written counter.
- `tla.peek(awaitable)` awaits a stand-in's call from a sync invariant.
- Every trace ends with its schedule. `--replay SCHEDULE` runs exactly that behaviour against the real code, faults included, and evaluates the invariants after each step; `tla_py.replay.replay(model, schedule)` does the same from a regression test.
- The checker replays the code from the initial state for every step it explores, so code under check must be deterministic given the schedule. When a replay reaches a different state than the recorded one (state in another module that isn't declared, randomness, the real clock), the check stops and says so. A task holding an object tla-py can't compare across an await stops the check with the local's name and line.

## Parity with TLA-ts

What [TLA-ts](https://github.com/aidenybai/tla-ts) supports, and where tla-py stands. Ticked items are released; the rest are in progress.

**Checking code**

- [x] Translate the module to TLA+ and check it with TLC; print the shortest trace that breaks a rule
- [x] State, actions, invariants and checks read from plain code; guards (an early return is not a step)
- [x] Values per type: bools, small ints, strings, literals, lists, tuples, dicts, sets, `TypedDict`, `Enum`, optionals
- [x] Interpreter errors fail a check; `--strict-throws` fails the model's own errors too
- [x] Deadlock checking (`--check-deadlock`)
- [x] Say which functions can't be checked and why (`--explain`)
- [ ] Classes and objects, data models (Pydantic, dataclasses, attrs) and decorated functions as checked code ([#7](https://github.com/theexperiencecompany/tla-py/pull/7))
- [ ] Separate model files that import the code under test, translated to TLA+ end to end (today imported code runs on the Python engine)

**Properties**

- [ ] `always`: a rule over each step (the state before and after)
- [ ] `eventually`, `always_eventually`, `eventually_always`, `leads_to`
- [ ] Fairness: `fair`, `strong_fair`
- [ ] State constraints: stop exploring past states a `constraint` rejects

**TLC and TLA+ specs**

- [x] Check a plain `Spec.tla` with its `Spec.cfg`
- [x] TLC's options: `-workers`, `-simulate`, `-depth`, `-dfid`, `-dump`, `-dumpTrace`, `-continue`, `-difftrace`, `-inv`, `-seed`, `-maxSetSize`, `-lncheck`, `-postCondition` and the rest
- [x] `--frame`: print the outline of the generated TLA+ (variables, actions, invariants)
- [x] Check several files in one run

**Proofs and API**

- [x] Prove TLA+ modules with TLAPM (`tla-py tlapm Module.tla`)
- [x] Python API: `compile`, `check`, `prove`, `parse_module`, `parse_config`, `format_value`

**Python semantics** (TLA-ts models all of ECMAScript; the Python equivalent)

- [ ] Library and built-in method calls (`str` and `list` methods, logging, `math`, `datetime`)
- [ ] Lists, dicts and sets shared between objects, changed in place
- [ ] Slices, string indexing and ordering, iterating sets, floats
- [ ] `async for`, `await` inside `finally`, `super()`

**Beyond TLA-ts**

- [x] `async def`: every `await` is a point where another call runs (TLA-ts skips async functions)
- [x] Real application code against Redis and database stand-ins, with injected I/O failures, logical time and trace replay
- [x] Every verdict cross-checked against running the real Python

Out of scope: a browser playground (TLA-ts runs in the browser; tla-py needs a Java runtime for TLC).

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

A record is built through its own class, so a Pydantic validator that rejects a combination removes it. A field with a default may also be left out; a `NotRequired` TypedDict key may be absent. Constraints on a field (`Field(ge=1, le=10)`, `Annotated[int, Ge(0)]`, `min_length`, `max_length`, `pattern`, `multiple_of`) narrow its values and add the values at each edge of a numeric range: `Field(ge=0, le=10)` gives 0, 1, 2, 3, 9 and 10. A field or parameter whose type can't be listed but has a default takes only its default, and tla-py says so. A record whose combinations pass 10,000 is refused with its widest field named, and so is a function whose argument lists pass 10,000, with its widest parameter named; a record that contains itself is refused.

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
tla-py model.py --frame                  # print the outline of the generated TLA+ first
tla-py model.py -workers 4 -simulate num=100   # TLC's options pass through where they keep the cross-check
tla-py Spec.tla                          # check a plain TLA+ spec with Spec.cfg, as TLC would
tla-py a.py b.py 'specs/*.tla'           # several files; exits with the first failing code
tla-py tlapm Module.tla                  # prove a module with TLAPM (pinned release, downloaded on first use)
```

From Python: `from tla_py import compile, check, prove, parse_module, parse_config, format_value`. See the [CLI reference](https://theexperiencecompany.github.io/tla-py/cli/) and the [Python API](https://theexperiencecompany.github.io/tla-py/api/).

Options: `--strict-throws` (fail on errors the model raises itself), `--check-deadlock`, `--max-states N`, `--max-tasks N` (async calls in flight at once, default 2), `--max-faults N`, `--max-clock-steps N`, `--replay SCHEDULE`, `--engine python`, `--no-cross-check`. fakeredis support is the `fakeredis` extra: `pip install 'tla-py[fakeredis]'`.

TLC runs with one worker, which searches breadth-first, so a trace it prints is a shortest one. A model that takes more than two seconds also gets a second TLC with a worker per idle core (up to 8; set `TLA_PY_WORKERS` to choose the count, `1` to turn it off): its pass ends the run sooner, and anything else is left to the single worker, so the verdict, state count and trace are the same either way.

Exit codes: 0 pass, 1 bad command line, 2 state bound reached, 3 can't translate, 4 the translation disagrees with Python, 5 TLC couldn't run (no Java), 11 deadlock, 12 invariant or check failed. A TLA+ spec exits with TLC's own codes (10 assumption, 13 liveness, 14 assert, 150 parse error, 151 config error, ...).

## Not supported yet

Temporal properties (`eventually`, fairness), task cancellation and timeouts, slices, string indexing and ordering, iterating sets, `*x` and `**x` in a call, objects in async models, and lists, dicts or sets shared between two names (tla-py refuses to translate code that changes a shared container in place).

## Development

```shell
uv run --group dev pytest -q
uv run python -m tests.fuzz.run 0 500 fuzz-out   # every non-"agree" line in fuzz-out/results.tsv is a bug
uv run python -m tests.fuzz.run 0 100 fuzz-async async   # async models; "refused" means both engines refused
uv run python -m tests.fuzz.run 0 100 fuzz-env env       # stand-in models with faults, against desugared twins that TLC checks
uv run python -m tests.fuzz.run 0 100 fuzz-objects objects   # classes, dataclasses, Enums, keywords, decorators
uv run python -m benchmarks.bench out.json [models...] --pause 3   # TLC's time per phase, checked against Python
uv run python -m benchmarks.bench --compare before.json out.json   # before/after table
```

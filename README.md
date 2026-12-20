# tla-py

Formally verify Python with [TLA+](https://lamport.azurewebsites.net/tla/tla.html).

tla-py translates a Python module into a TLA+ spec and checks it with TLC, the official TLA+ model checker. It tries every action, with every argument, from every reachable state, and prints the shortest sequence of calls that breaks a rule you wrote down. It is a Python counterpart of [TLA-ts](https://github.com/aidenybai/tla-ts).

**Docs:** https://theexperiencecompany.github.io/tla-py/ · **For AI agents:** [llms.txt](https://theexperiencecompany.github.io/tla-py/llms.txt), the whole tool on one page · **Finding bugs:** [the method](https://theexperiencecompany.github.io/tla-py/finding-bugs/), plus an agent skill in `skills/finding-bugs/`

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

An `await` in a `finally:` block is a step like any other: the return or error the block is finishing carries on after it. Anything else a task awaits (undeclared I/O, other libraries' futures) stops the check with the construct and line. An `async for` over one of the module's own async generators translates: each `await` inside the generator and each item it yields is a step where another task runs. Both engines explore the same interleavings: the direct engine replays each schedule on fresh coroutines (see `src/tla_py/tasks.py`).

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

## Properties: rules about steps and about the future

An invariant says a bad state is never reached. Decorators state the rest of what TLA+ and TLA-ts check:

```python
# job.py: a job starts, then finishes
from typing import Literal

import tla_py as tla

status: Literal["queued", "running", "done"] = "queued"


@tla.fair
def start() -> None:
    global status
    if status != "queued":
        return
    status = "running"


@tla.fair
def finish() -> None:
    global status
    if status != "running":
        return
    status = "done"


@tla.eventually
def finishes() -> bool:
    return status == "done"


def _is_done() -> bool:
    return status == "done"


@tla.leads_to(_is_done)
def is_running() -> bool:
    return status == "running"
```

| Decorator | Meaning |
| --- | --- |
| `@tla.always` | The function returns `True` for every step. It takes one parameter, the state before the step (`before.status`), and reads the state after from the module |
| `@tla.eventually` | The function returns `True` at some point of every behaviour |
| `@tla.always_eventually` | It returns `True` again and again, forever |
| `@tla.eventually_always` | From some point on, it returns `True` forever |
| `@tla.leads_to(other)` | Whenever it returns `True`, `other` returns `True` then or later. `other` can be a private helper |
| `@tla.fair`, `@tla.strong_fair` | On an action: behaviours that neglect it are ruled out |
| `@tla.constraint` | The search goes no further from a state where it doesn't return `True` |

Take the job above without the two `@tla.fair`, and `finishes` fails:

```text
$ tla-py job.py
Error: Temporal property finishes was violated.
Error: The following behavior constitutes a counter-example:
State 1: <Initial predicate>
  status = 'queued'
State 2: <start()>
  status = 'running'
State 3: Stuttering
```

- A behaviour may stop: `Stuttering` means the state stays the same forever, because nothing in the file says `finish` is ever called. A liveness property fails when the model can stall, until its actions are fair.
- `@tla.fair` (weak fairness, TLA+'s `WF`) rules out a behaviour where the action could change state from some point on, without a break, and is never called. `@tla.strong_fair` (`SF`) also rules out one where the action can change state again and again, with breaks, and is never called: a `send` that only works while a flapping server is up needs it. Fairness holds per argument list, as TLA-ts's does: `@tla.fair` on `send(to)` makes each `send(to)` fair. Each fair argument list is one condition for TLC's liveness check, whose time grows quickly with them, strongly fair ones most.
- On an `async def`, fairness covers starting it with each argument list and each of its tasks in flight: a fair task that can run is eventually resumed. On real application code it also covers the I/O its tasks wait on being answered; logical time passing is never fair.
- `Back to state N` ends a counterexample that loops: the behaviour repeats states N to the last forever.
- Properties and constraints are zero-argument functions that read state and return a bool; a property holds where the function returns `True`, and an error the model raises itself counts as not holding. An interpreter error in one fails the check, as in an invariant. An `@tla.always` function that raises breaks its rule on that step.
- A constraint cuts the search the way TLC's `CONSTRAINT` does: a state it rejects is still checked against the invariants (and the step into it against `@tla.always` rules), but not counted and not explored. A bug that needs a longer run is outside the search.
- An `@tla.always` property is a safety rule, checked on every step during the search, so its trace is a shortest one. The liveness properties are checked once the whole state graph is built.

How it is checked: the translation states each property for TLC (`PROPERTY`, `<>`, `[]<>`, `<>[]`, `~>`, `[][A]_vars`), the fairness as `WF_vars`/`SF_vars` conjuncts of `Spec`, and each constraint as a `CONSTRAINT`, and TLC checks liveness on the whole state graph (`-lncheck final`). The Python search builds the same state graph and looks for a fair loop that violates the property: it splits the states the property allows into strongly connected components, keeps a component when one loop through all of it is fair (an edge takes each fair action, or a state disables it), drops the states that enable a neglected strongly fair action and splits again, and reports the first fair component in the order TLC's depth-first search finds one, entered at its root. Which lasso a search reports depends on the order it walks the graph, so the cross-check doesn't compare the two lassos with each other: it replays TLC's on the real Python, and checks that each engine's lasso is a real, fair counterexample to the property it names in the Python state graph (`src/tla_py/liveness.py`).

## Parity with TLA-ts

What [TLA-ts](https://github.com/aidenybai/tla-ts) supports, and where tla-py stands. Ticked items are released; the rest are in progress.

**Checking code**

- [x] Translate the module to TLA+ and check it with TLC; print the shortest trace that breaks a rule
- [x] State, actions, invariants and checks read from plain code; guards (an early return is not a step)
- [x] Values per type: bools, small ints, strings, literals, lists, tuples, dicts, sets, `TypedDict`, `Enum`, optionals
- [x] Interpreter errors fail a check; `--strict-throws` fails the model's own errors too
- [x] Deadlock checking (`--check-deadlock`)
- [x] Say which functions can't be checked and why (`--explain`)
- [x] Classes and objects, data models (Pydantic, dataclasses, attrs) and decorated functions as checked code ([#7](https://github.com/theexperiencecompany/tla-py/pull/7))
- [ ] Separate model files that import the code under test, translated to TLA+ end to end: functions and plain classes from the standard library and site-packages translate from their source, and so do iterators kept between calls (`iter()`, `next()`) and functions and bound methods as values (`write = parts.append`); and so do lambdas kept as values (`f = lambda x: x + n`, a lambda passed to a function, `pattern.sub(function, text)`); and so do namedtuples (`collections.namedtuple`, `typing.NamedTuple`: fields, unpacking, `_replace`, `isinstance`) and `dict` subclasses with `__missing__`; such a class that defines methods of its own, and C code with no pure-Python version, don't yet

**Properties**

- [x] `always`: a rule over each step (the state before and after)
- [x] `eventually`, `always_eventually`, `eventually_always`, `leads_to`
- [x] Fairness: `fair`, `strong_fair`
- [x] State constraints: stop exploring past states a `constraint` rejects

**TLC and TLA+ specs**

- [x] Check a plain `Spec.tla` with its `Spec.cfg`
- [x] TLC's options: `-workers`, `-simulate`, `-depth`, `-dfid`, `-dump`, `-dumpTrace`, `-continue`, `-difftrace`, `-inv`, `-seed`, `-maxSetSize`, `-lncheck`, `-postCondition` and the rest
- [x] `--frame`: print the outline of the generated TLA+ (variables, actions, invariants)
- [x] Check several files in one run

**Proofs and API**

- [x] Prove TLA+ modules with TLAPM (`tla-py tlapm Module.tla`)
- [x] Python API: `compile`, `check`, `prove`, `parse_module`, `parse_config`, `format_value`

**Python semantics** (TLA-ts models all of ECMAScript; the Python equivalent)

- [x] Library and built-in method calls (`str` and `list` methods, logging, `math`, `datetime`)
- [x] Lists, dicts and sets shared between names, objects and calls, changed in place, in async models too
- [x] Slices, string indexing and ordering, iterating sets, floats, and `float()` of a string read exactly as CPython reads it
- [x] `await` inside `finally`, `super()`
- [x] `async for` over the module's own async generators, in translated code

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
- A call that changes state (a function that writes module state, a method that sets attributes, a constructor) may sit inside an expression: tla-py moves it into a statement of its own after the operands Python evaluates first, so evaluation order is unchanged. On the right of `and`/`or` or in one arm of an if-expression it becomes the `if` statement Python runs, so it runs only when Python would. Inside a comprehension or a while test it is refused.
- Keyword arguments in any order, defaults, keyword-only parameters, `*args` and `**kwargs` in a def, in both engines. A call may end its positional arguments with `*x`: x's items fill the parameters left, then `*args`, and the wrong number of them raises `TypeError`, as the call runs.

Lists, dicts and sets are shared the way Python shares them: two names, two objects or a caller and the function it calls can hold one list, and a change through one (`append`, `x[k] = v`, `+=`) is seen through every other. A copy (`list(x)`, `x[:]`, `.copy()`, `dict(x)`) is a new list holding the same items. `iter(x)` makes an iterator that `next()` and `for` loops advance, a `for` loop over a list sees items appended or removed while it runs, and a method such as `parts.append` can be kept in a variable or passed to a function and called later. `[[]] * n`, which repeats one inner list n times, is refused with the line. `super().method(...)` with no arguments runs the next class's method in the receiver's MRO, as Python does, and `super().__init__()` reaching `object` does nothing.

- A class's own `__eq__`, `__ne__`, `__len__`, `__bool__`, `__contains__`, `__getitem__`, `__repr__` and `__str__` run for `==`, `!=`, `len()`, `bool()`, `in`, `x[k]`, `str()`, `repr()` and f-strings, in Python's order (the left operand's `__eq__`, then the right's, then identity). Any other operation that would run a special method (an object's truth in an `if`, hashing it, comparing it inside a list, iterating it) stops the check with a gap. `__slots__` classes, `type(x)` as a value, and a library's own exception classes work too.

A set of objects, a class with its own `__getattr__`, `__setattr__` or `__delattr__`, a subclass of a built-in value type other than a namedtuple or a `dict` subclass (whose own methods, past `__missing__`, are refused), and objects in a model with async actions are not translated yet.

## Library code

A function or class the model imports from the standard library or site-packages is translated from its own source, with the same rules as the model's code, and so are the functions and classes it calls in turn. So a model can call `posixpath.normpath`, `textwrap.dedent` or a parser class from a package and TLC checks that code too.

- A function written in C is translated from the pure-Python version its module falls back to when the C one can't be imported (`posixpath.normpath`). C code with no such version is translated only for the calls tla-py models (the `str` methods, `math`, `json.dumps` and the rest); any other stops the check where a call reaches it.
- A `str` holds any ASCII character, control characters included, and the characters past ASCII the program holds that behave as punctuation (U+FFFD, U+2019); `bytes` hold bytes below 128. A letter, digit or space past ASCII is refused where it is spelled.
- A generator runs to its end where it is used up at once (a `for` loop, a comprehension, `list(...)`, `"".join(...)`); a `for` loop sees its items, then the exception it raised after them. A generator that changes state, or one kept to use later, is refused.
- A library cache filled in only when it is `None` (`global G; if G is None: G = ...`) is computed afresh on each call, since it changes no result.
- A regular expression is compiled by CPython's own parser when it is fixed in the code; one the code builds at run time (`re.sub("(?m)^" + margin, "", text)`) is compiled when the call runs, for literals, escapes, classes, `.`, `^`, `$`, groups, `|` and repeats under the flags `A`, `I`, `M` and `S`. Any other construct in a built pattern stops the check with the reason.
- A float is held exactly, as a 32-bit int over a power of two, so `/` gives CPython's float when the quotient is one (`3 / 4`). A quotient that isn't (`2 / 255`) stops the check with a gap where it runs: CPython rounds it to a 53-bit float, which TLC's ints can't hold, and carrying the exact fraction instead would change what `str()`, `==` near the rounded value and every later float operation give.
- A library line tla-py can't translate (a C call, a lambda, an int past TLC's 32-bit range) stops the check only when it runs, so the rest of the function is still checked. `--explain` names it.
- A namedtuple or `dict` subclass from a library is a tuple or dict that keeps its class, as one in the model is; one with methods of its own, or a subclass of another built-in value type (`str`), stops the check where it is used.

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

TLC's output is kept in tla-py's cache (`~/.cache/tla-py/tlc-results`), keyed by a hash of the generated modules, the TLC and JVM options, the TLC jar and the Java runtime, so checking an unchanged model again skips TLC; its trace is still replayed on the real Python. Set `TLA_PY_TLC_CACHE=0` to always run TLC.

Exit codes: 0 pass, 1 bad command line, 2 state bound reached, 3 can't translate, 4 the translation disagrees with Python, 5 TLC couldn't run (no Java), 11 deadlock, 12 invariant, check or `@tla.always` rule failed, 13 temporal property violated. A TLA+ spec exits with TLC's own codes (10 assumption, 13 liveness, 14 assert, 150 parse error, 151 config error, ...).

## Not supported yet

Task cancellation and timeouts, slices, string indexing and ordering, iterating sets, `**x` in a call and `*x` before another positional argument, objects in async models, and an awaiting loop over `d.items()`, `d.keys()` or `d.values()`.

## Development

```shell
uv run --group dev pytest -q
uv run python -m tests.fuzz.run 0 500 fuzz-out   # every non-"agree" line in fuzz-out/results.tsv is a bug
uv run python -m tests.fuzz.run 0 100 fuzz-async async   # async models; "refused" means both engines refused
uv run python -m tests.fuzz.run 0 100 fuzz-env env       # stand-in models with faults, against desugared twins that TLC checks
uv run python -m tests.fuzz.run 0 100 fuzz-objects objects   # classes, dataclasses, Enums, keywords, decorators
uv run python -m tests.fuzz.run 0 100 fuzz-heap heap         # lists, dicts and sets shared between names and calls
uv run python -m tests.fuzz.run 0 100 fuzz-heap-async heap-async   # the same, in async actions that await while they hold one
uv run python -m tests.fuzz.run 0 500 fuzz-props props   # models with properties, fairness and constraints; props-async too
uv run python -m benchmarks.bench out.json [models...] --pause 3   # TLC's time per phase, checked against Python
uv run python -m benchmarks.bench --compare before.json out.json   # before/after table
```

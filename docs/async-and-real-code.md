# Async and real code

Most real bugs aren't in one function. They happen when two requests run at the same time, or when a call fails halfway through. This page shows how tla-py finds those bugs, first in small async models, then in your real application code.

## Two requests at once

Two requests each read a counter, wait, then write it back plus one:

```python
# lost_update.py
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
    await asyncio.sleep(0)   # another request can run here
    count = seen + 1
    finished += 1


def counts_every_increment() -> bool:
    return count == finished
```

```text
$ tla-py lost_update.py
…
Error: Invariant counts_every_increment is violated.
…
State 3: <increment() [task 2]>
  count = 0
  started = 2
  finished = 0

State 4: <increment() resumes [task 1]>
  count = 1
  started = 2
  finished = 1

State 5: <increment() resumes [task 2]>
  count = 1
  started = 2
  finished = 2
```

Both requests read `0` before either writes, so one increment is lost.

How tla-py runs async code:

- Each `async def` in the file is a request. tla-py runs up to two at once by default; `--max-tasks` changes that.
- A request runs until its next `await`. At every `await`, tla-py tries letting each other request go first.
- In the trace, `[task 1]` and `[task 2]` tell the requests apart, and `resumes` means a request carried on after an `await`.

### Fix it with a lock

A module-level `asyncio.Lock` works as it does in asyncio. Hold it across the read and the write, and the check passes:

```python
lock = asyncio.Lock()


async def increment() -> None:
    global count, started, finished
    if started == 2:
        return
    started += 1
    async with lock:
        seen = count
        await asyncio.sleep(0)
        count = seen + 1
    finished += 1
```

## Real code that talks to Redis or a database

You can check your real application code too, without a real Redis or database. You give tla-py a stand-in, such as `fakeredis`, and tla-py treats every call to it as a point where:

1. **another request can run**, and
2. **the call can fail**, either before it happens (a `ConnectionError`) or after it happened (a `TimeoutError`: the write landed, but your code never heard back).

The second kind of failure finds a common bug: you claim something, a later step fails, and the claim is never given back.

Here is the application code. It claims a job in Redis, then does it:

```python
# app.py
from redis.asyncio import Redis

redis = Redis()                    # production's client; the model swaps in a stand-in
jobs: list[str] = []


async def dispatch(conversation_id: str, tool_call_id: str) -> None:
    key = f"dispatch:{conversation_id}:{tool_call_id}"
    if not await redis.set(key, "1", nx=True, ex=600):
        return                     # already claimed by another delivery
    jobs.append(tool_call_id)      # the work
```

And here is the model that checks it, unchanged:

```python
# model.py
import fakeredis
import tla_py as tla

import app                               # your real code, unchanged

redis = fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)
tla.bind(app, redis=redis)               # make your code use the stand-in
tla.environment(redis)                   # every Redis call can pause or fail
tla.state(app.jobs, name="jobs")         # app.jobs is state too
in_flight = 0


@tla.max_calls(2)                        # the request arrives at most twice
async def deliver() -> None:
    global in_flight
    in_flight += 1
    try:
        await app.dispatch("c1", "t1")   # claims a Redis key, then does the work
    finally:
        in_flight -= 1


def claim_is_never_stranded() -> bool:
    claimed = tla.peek(redis.exists("dispatch:c1:t1"))
    return in_flight > 0 or not claimed or "t1" in app.jobs
```

Your code must be importable from the model: next to it, installed in the environment, or on `PYTHONPATH`.

```text
$ tla-py model.py
…
State 2: <deliver() [task 1]: waits on redis SET dispatch:c1:t1 1 NX EX 600>
  in_flight = 1
  redis = {}
  jobs = []

State 3: <I/O answers [task 1]: redis SET dispatch:c1:t1 1 NX EX 600 raised TimeoutError (injected, after the call ran)>
  in_flight = 1
  redis = {'dispatch:c1:t1': '1' (ttl 600s)}
  jobs = []

State 4: <deliver() resumes [task 1]: the task ended with the injected TimeoutError>
  in_flight = 0
  redis = {'dispatch:c1:t1': '1' (ttl 600s)}
  jobs = []

Replay it: tla-py model.py --replay 'init 0; start deliver 0; settle 1 !2; resume 1'
…
```

The Redis write landed, the reply timed out, and the claim is held with no job done until its 600-second expiry. The `Replay it` line re-runs exactly these steps on your real code, so you can confirm a fix.

### What you can tell tla-py

| You write | It means |
| --- | --- |
| `tla.environment(obj)` | Every call on this object can pause and fail |
| `tla.bind(module, name=obj)` | Make your code use the stand-in |
| `tla.state(obj, name=...)` | This object outside the model is state too |
| `@tla.max_calls(n)` | This action happens at most n times |
| `tla.peek(...)` | Read a stand-in's value inside a rule |
| `tla.clock` | Time only moves when tla-py moves it, so keys expire and timeouts fire at a chosen moment |
| `@tla.expected(Error)` | With `--crashes`, this action may end with this exception |
| `--skip-orders` | Leave out orders of steps that shouldn't matter: faster, but a pass is weaker |
| `--max-faults N` | How many calls may fail in one run (default 1; 0 turns failures off) |
| `--replay '<schedule>'` | Re-run one printed trace against your real code |
| `--crashes` | Report any exception the model doesn't expect, even with no rules |

**Read the keys you need, not all of them.** Two requests can make the same keys in a different order. tla-py counts both ways as one state, which keeps the search small: the only thing that could tell them apart is a look at every key. When your code or a rule does that (`KEYS`, `SCAN`, a Lua script), tla-py keeps the two apart, and the search can be ten times larger. So write a rule with `tla.peek(redis.get("claim:42"))`, not with `redis.keys("*")`. A model with an `@tla.always` rule also keeps them apart.

### Skipping orders that shouldn't matter

Two requests that each make four calls to Redis can be interleaved in thousands of ways. When they touch different keys, all of those orders end the same, so one would be enough. With `--skip-orders`, tla-py leaves the others out:

```text
$ tla-py two_users.py --max-faults 0 --skip-orders
…
Model checking completed. No error has been found.
57 states generated, 54 distinct states found, 0 states left on queue.
The depth of the state graph search is 19. Finished in 0.13s.
Skipped orders that shouldn't matter (18 steps), so this is weaker than a pass without --skip-orders.
```

Without the option, the same model has 180 states. It works for calls to Redis, through fakeredis. In a model without it, every order is tried.

**What it can miss.** tla-py skips an order when it sees two steps share nothing. If they share something it doesn't see change, it can skip the one order that has a bug. It looks at your variables, your objects, what your classes and functions hold, and every Redis key. It doesn't look at what a library keeps for itself, unless you declare it with `tla.state(...)`. So use `--skip-orders` to find bugs in a model that is too large otherwise, and check without it when a pass has to mean that no order breaks a rule.

Two steps count as sharing something in these cases:

- **They touch the same thing.** That is: the same Redis key, a variable, an object, a lock, the clock, or a key that can expire. tla-py sees which keys a Redis command touches. It can't see what Python code reads, so it assumes that code reads every variable and object there is.
- **Your rules can see it.** If a rule reads a key, a write to that key is never skipped over.
- **tla-py can't tell.** One command that may touch any key (`SCAN`, `KEYS`, `FLUSHDB`, a Lua script, a command tla-py doesn't know) switches skipping off for the whole model. So does a rule about steps or about the future (`@tla.always`, `@tla.eventually` and the others), a `functools` cache in the model, a look at `asyncio.all_tasks()`, a module of yours that only a function imports, and a change to something only a name reaches, such as an attribute of a class or a list in a function's default. The run says why.

When `--skip-orders` finds a broken rule, tla-py also tries every order, so you get the shortest path to it.

**Past `--max-states`.** When a search of every order reaches `--max-states`, its answer is "incomplete", with or without the option. tla-py then looks once more, skipping orders, with the same limit. If that breaks a rule, it runs those steps again on your code and reports the bug like any other:

```text
Error: Invariant one_at_a_time is violated.
…
Found by skipping orders, after the search of every order stopped at --max-states: there may be a shorter way there.
```

If it finds nothing, the answer stays "incomplete" (exit 2), never a pass.

## Code that starts its own tasks

Real async code rarely awaits one thing at a time. It calls `asyncio.gather`, opens a `TaskGroup`, starts background work with `create_task`, and passes items over a `Queue`. Agent frameworks (LangGraph, openai-agents, pydantic-ai, llama-index workflows) do all of this inside one call.

tla-py runs your code on real asyncio, on an event loop it controls. Every task the code starts, yours or a framework's, is a task tla-py schedules. Whenever more than one task could run next, tla-py tries each one.

It also follows a task into the code it waits for, through whatever asyncio puts in between: `wait_for`, `gather`, `shield`, `wait`, a `TaskGroup`, an async generator or an object with `__await__`. If a task awaits something tla-py can't compare, the check stops and names it.

```python
# fan_out.py
import asyncio

import tla_py as tla

count = 0
finished = False


async def bump() -> None:
    global count
    seen = count
    await asyncio.sleep(0)
    count = seen + 1


@tla.max_calls(1)
async def fan_out() -> None:
    global finished
    await asyncio.gather(bump(), bump())
    finished = True


def counts_both() -> bool:
    return not finished or count == 2
```

```text
$ tla-py fan_out.py
…
Error: Invariant counts_both is violated.
…
State 7: <fan_out() resumes [task 1]>
  count = 1
  finished = True

Replay it: tla-py fan_out.py --replay 'init 0; start fan_out 0; resume 3; resume 4; resume 3; resume 4; resume 1'
…
```

The two `bump` tasks are tasks 3 and 4. Tasks your actions start are numbered after the ones tla-py starts itself (`--max-tasks`), in the order they were created.

The same works for:

- `asyncio.gather`, `asyncio.as_completed`, `asyncio.TaskGroup`, `create_task`, `ensure_future`, and anyio task groups on the asyncio backend;
- waiting on an `asyncio.Queue`, `Event`, `Semaphore`, `Condition` or `Lock`;
- cancelling: `task.cancel()`, and a `TaskGroup` cancelling the other tasks when one fails;
- `async for` over an async generator, and a generator or a coroutine your code holds while it waits.

A call to a stand-in from any of these tasks can still pause and fail, as above.

### Timeouts

`asyncio.timeout` and `asyncio.wait_for` run on tla-py's clock, which only moves when tla-py moves it. Your code takes no time to run, so time moves only while every task is waiting: on an I/O call, a lock, a queue or a sleep. At each such point tla-py tries letting the time run out, so you see both outcomes: the call finishes, or it times out.

```python
# slow.py
import asyncio

import tla_py as tla

result = ""


async def _call() -> str:
    await asyncio.sleep(5)
    return "answered"


@tla.max_calls(1)
async def slow() -> None:
    global result
    try:
        result = await asyncio.wait_for(_call(), timeout=1)
    except TimeoutError:
        result = "timed out"


def never_times_out() -> bool:
    return result != "timed out"
```

```text
$ tla-py slow.py
…
State 3: <time passes to +1s: timeout fires [task 1]>
  result = ''
  time = '+1s'

State 4: <slow() resumes [task 1]>
  result = 'timed out'
  time = '+1s'
…
```

A timeout never fires before a shorter `asyncio.sleep` has ended, so `wait_for(sleep(0.5), timeout=1)` never times out. Each timeout that fires costs one clock step, and `--max-clock-steps` (default 1) says how many may happen in one run.

## Checking a framework

You can check a whole framework call, such as openai-agents' `Runner.run` or LangGraph's `graph.ainvoke`, the same way. Call it from an action, declare the objects it talks to with `tla.environment(...)` or `tla.state(...)`, and write the rule. [`examples/frameworks/`](https://github.com/theexperiencecompany/tla-py/tree/main/examples/frameworks) has one of each. Each comes with a copy that has a bug planted in the library, so you can watch tla-py find it:

```text
$ tla-py examples/frameworks/openai_agents_tool_cap_uncapped.py --max-tasks 1 --max-faults 0
…
Error: Invariant cap_holds is violated.
…
  Gate = {'active': 3, 'peak': 3, 'total': 3}
…
```

Things to know:

- **Which orders tla-py tries.** Your own code (the files next to your model) can run in any order, at every `await`. A framework's own tasks keep the order asyncio gives them: first in, first out. What is still a choice: which I/O call is answered first, when a timeout fires, when a request arrives, and what your code does in between. Without this limit a framework run couldn't be checked: one `Runner.run` starts about 60 small tasks, and every order of all of them would never finish. `--every-order` tries every order of the framework's tasks too.
- **One call at a time.** A rule about one call (a cap per run) breaks when two calls overlap. Use `--max-tasks 1` to run one call at a time.
- **Turn off failures you don't need.** `--max-faults 0` skips injected failures when the rule isn't about them. Each one multiplies the search.
- **Use the async path.** tla-py doesn't handle threads (see [Threads](#threads)). For LangGraph, call `await graph.ainvoke(...)` with `async def` nodes.
- **Declare library state your rule reads.** tla-py sees what your model and its tasks can reach. A cache or counter that a library keeps at module level isn't part of the state unless you declare it with `tla.state(...)`.
- **Expect it to be slow.** A framework run checks tens of states per second, not thousands. A task waiting at an `await` can't be copied, so to try another order tla-py runs the framework again from the start, and goes on from there as far as it can. Keep the run small (a few tool calls). A long search prints its progress every minute.

## The same result every time

To replay a trace, tla-py must get the same result each time it runs the same steps. So while your code runs, tla-py makes these calls give the same answers every time:

| Call | What it returns |
| --- | --- |
| `time.time()`, `time_ns()`, `datetime.now()`, `utcnow()`, `today()` | tla-py's clock, which starts at 2026-01-01 00:00 UTC |
| `time.monotonic()`, `perf_counter()` | Seconds since that start |
| `uuid.uuid4()`, `random.random()` and the other `random` functions, a new `random.Random()`, `os.urandom()`, `secrets` | Numbers from a fixed seed. Each task has its own seed, so one task's numbers don't depend on when another task ran |
| `uuid.uuid1()`, and any `uuid6()` or `uuid7()` (the `uuid6` package, LangGraph's own copy) | Ids that still go up in the order they were made |

This works however the code imported the function (`from time import time` included).

Anything else that changes between runs, such as a counter a library keeps at module level, stops the check. tla-py names the first step that came out different:

```text
tla-py can't check determinism.py: replaying the schedule init 0; start take 0; resume 1 reached a different state than recording it did, first after step 2 (resume 1): module state last. …
```

Declare that state with `tla.state(...)`, or keep it out of the code under check.

## Crash mode: report any exception

Sometimes you don't have a rule to write yet. You just want to know whether the code can crash. `--crashes` runs every order of every task, like a normal check, and reports any exception an action ends with, even when the model has no rules:

```python
# close.py
import asyncio

import tla_py as tla

open_connections = 1


@tla.max_calls(2)
async def close() -> None:
    global open_connections
    if open_connections == 0:
        return
    seen = open_connections
    await asyncio.sleep(0)
    if open_connections != seen:
        raise RuntimeError("closed twice")
    open_connections -= 1
```

```text
$ tla-py close.py --crashes
…
Error: Crash: RuntimeError: closed twice at close.py:16, which the model doesn't expect
…
State 5: <close() resumes [task 2]>
  (raised)
…
```

It also reports an exception in a task nothing ever awaited, which plain asyncio only logs.

Some exceptions are part of the design, like a `ValueError` for bad input. Tell tla-py about them and it won't report them:

```python
@tla.expected(ValueError)       # this action may end with a ValueError
async def submit(...) -> None:
    ...
```

or on the command line: `tla-py model.py --crashes --expect ValueError --expect app.errors.Conflict`.

Failures tla-py injected at a stand-in, and errors your code raised while handling one, are never crashes: the stand-in failing is the point.

## Races found from your tests, with no rule written

Some rules hold for almost any async code, so tla-py can check them without you writing anything. Give it a file and the tests that use it:

```shell
tla-py bank.py --tests tests/test_bank.py
```

tla-py runs your tests, and wherever one calls an async method, it runs that test again up to the call and does something else there. Your test has already made the real objects, fake clients and arguments, so nothing needs a type hint or a copy.

### Two calls at once are like one after the other

Say your test pays once from a wallet that holds 3:

```python
class Wallet:
    def __init__(self, bank):
        self.bank = bank

    async def pay(self, amount):
        left = await self.bank.balance()
        if left < amount:
            return False
        await self.bank.set_balance(left - amount)
        return True
```

tla-py makes the call twice at once, in every order the answers from outside allow. It also makes both calls one after the other, in each order. If the two calls at once end in a way that no order one after the other gives, they got in each other's way:

```text
Worth a look: tla-py also ran the tests again to make their async calls at once (all pairs, 20 runs). These don't fail the check, as no rule says they may not happen.
  Two calls at once end in a way that making them one after the other never does
    the first call, Wallet.pay(2), gives True
    the second call, Wallet.pay(2), gives True
    one after the other: the first gives True, and the second gives False
    after the first call starts, then the second call starts, then the first call reaches balance, then the second call reaches balance, …
    where the test's own stand-ins (balance, set_balance) were made to pause, as the real calls do
    in tests/test_bank.py::test_pay
    tla-py bank.py --tests tests/test_bank.py::test_pay --replay 'at-once 0 0 own'
```

The first line says how often your tests ran again: 20 times here, and often thousands of times for a whole test suite, each cut short part way. With fakes that costs nothing. If your tests call a paid API, or write to a database others use too, add `--tests-once`: tla-py then runs them only once, and doesn't look for races.

- **Which calls:** each async call your test makes, together with itself and with every other method the test called on that object before. When one call waits for the other, as for a lock, tla-py also tries a third that comes just as the first is let go.
- **Stand-ins pause:** a mock or a fake client answers at once, and the real one doesn't. So an `AsyncMock`, and every `async def` your tests define, is made to pause before and after its work. The report names them.
- **One user's objects are left out:** a query you build call by call, and a protocol that raises when its calls come out of turn.
- **What counts:** only what the calls give back. An answer a call never gives on its own, like "already running", is how code says it is busy, and is not reported.

### A call stopped part way leaves nothing behind

A caller can give up on any call: a timeout runs out, or the user closes the page. And what the call asks for can fail. If the code took a lock or noted "in progress" before that point, it must let go of it.

So tla-py has another user make the call first, stops it at one of its waits, by cancelling it or by making the stand-in it waits for raise `ConnectionError`, and then lets your test go on. The test's calls must work as if the stopped call had never been made, or as if it had finished:

```python
class Gate:
    def __init__(self, work):
        self.work, self.lock = work, asyncio.Lock()

    async def run(self, name):
        await self.lock.acquire()
        result = await self.work(name)
        self.lock.release()
        return result
```

```text
  A call that is stopped part way leaves something behind: the next call never ends
    the stopped call, Gate.run('a'), is cancelled while it waits for a mock
    the next call, Gate.run('a'), never ends
    if the stopped call is never made, it gives None
    where the test's own stand-ins (a mock) were made to pause, as the real calls do
    in tests/test_gate.py::test_run
    tla-py gate.py --tests tests/test_gate.py::test_run --replay 'stopped 0 0 own cancelled 0'
```

- **Which calls count:** only a later call that gives the same whether the stopped one was never made or was made whole. One that may be made only once, such as a job that runs one time, has its own reasons to end otherwise. So a claim that is kept for good after a failure is not found here: write [a rule](#real-code-that-talks-to-redis-or-a-database) for that.
- **Not reported:** code that answers a failure on purpose, by raising it again or by refusing for a while as a circuit breaker does, and a connection that closes itself and says so.
- **A lock that is never let go is always reported:** a later call that waits for it forever counts even if a finished call would have kept the lock too, as only a call that finished has someone to let it go.
- **Real connections:** if your tests talk to a server on this machine, the call is stopped while it waits for the reply. That finds a connection given back with someone else's reply still on its way.

### Good to know

- **Your tests run many times.** Turn that off with `--tests-once` when they reach something real that costs money or that others share.
- **Worth a look, not a verdict.** These findings come from no promise of yours, so they never fail the check. Some code is meant for one user at a time: a parser, a request body. Say so in its docstring and move on.
- **Replay it.** The last line of each finding runs that one situation again. After your fix it says that it no longer happens.
- **Time.** tla-py takes a minute of processor time to look for async calls in your tests and another to try them, and at most three minutes for each when your tests wait for something real. Then it stops, or is stopped after eight minutes in any case, and says how many pairs of calls and tests it got to, and how many tests broke off, as they ended the process they ran in. Give it one file and one test file to go deeper.
- **Slower for some projects, mostly on macOS.** Each run is made in a copy of the process, which takes a few hundredths of a second. Some libraries break in a copy. On macOS that happens to a project that asks for the system's proxies as it is imported, as `httpx.Client()` at the top of a module does. tla-py notices, and starts a new process for each run instead. A small project then takes about half a second a run, and one that is slow to import takes longer, so tla-py gets to fewer pairs in the same time.
- **Left alone:** tests that need a thread, and tests that don't pass on tla-py's own event loop and clock. Only methods are tried so far, not functions outside a class.

## Threads

tla-py doesn't try different orders of threads yet. When code under check starts a thread inside a step (`run_in_executor`, `asyncio.to_thread`, a `ThreadPoolExecutor`), the check stops and names the line:

```text
tla-py can't check threads.py: threads.py:15 starts a thread (ThreadPoolExecutor.submit of Context.run); tla-py doesn't interleave threads yet, so it can't check this step. …
```

Many frameworks have an async path that stays on one thread. For LangGraph, call `await graph.ainvoke(...)` and write the nodes as `async def`.

## Good to know

- Real code is checked by running it, not by translating it to TLA+. tla-py picks this for you, and says so when it starts.
- A task cancelled before it ever ran never starts its body, exactly as in asyncio.
- Not supported yet: threads (see above), and awaiting something that isn't an asyncio future. tla-py stops and names the line.

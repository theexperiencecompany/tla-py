# Async and real code

Races live between `await`s. tla-py treats every `await` as a point where another call can run, and every database or network call as a point where the call can also fail.

## Async functions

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

## Real application code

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

# Async and real code

Most real bugs aren't in one function. They happen when two requests run at the same time, or when a call fails halfway through. This page shows how tla-py finds those.

## Two requests at once

Here are two requests that each read a counter, wait, then write it back plus one:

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
Error: Invariant counts_every_increment is violated.
State 2: <increment() [task 1]>
State 3: <increment() [task 2]>
State 4: <increment() resumes [task 1]>
State 5: <increment() resumes [task 2]>     count = 1, finished = 2
```

Both requests read `0` before either writes, so one increment is lost. tla-py found it because it lets other code run at every `await`.

### How it works

- Each `async def` you export is a **request**. tla-py starts up to two at once by default (`--max-tasks` changes that).
- A request runs until its next `await`. At every `await`, tla-py tries letting each other request go first.
- In the trace, `[task 1]` and `[task 2]` tell the two requests apart, and `resumes` means a request continued after an `await`.

### Locks

A module-level `asyncio.Lock` works the way it does in asyncio. Wrap the read and write in it and the bug above goes away:

```python
lock = asyncio.Lock()

async def increment() -> None:
    ...
    async with lock:
        seen = count
        await asyncio.sleep(0)
        count = seen + 1
```

## Real code that talks to Redis or a database

You can check your real application code too, without a real Redis or database. You give tla-py stand-ins (for example `fakeredis`), and tla-py treats every call to them as a point where:

1. **another request can run**, and
2. **the call can fail**, either before it happens (a `ConnectionError`) or after it happened (a `TimeoutError`: the write landed, but your code never heard back).

That second kind of failure finds a very common bug: you claim something, a later step fails, and the claim is never given back.

```python
# model.py
import fakeredis
import tla_py as tla

from app import dispatch as app          # your real code, unchanged

redis = fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)
tla.bind(app, redis=redis)               # make your code use the stand-in
tla.environment(redis)                   # every Redis call can pause or fail


@tla.max_calls(2)                        # the request arrives at most twice
async def deliver() -> None:
    await app.dispatch("c1", "t1")       # claims a Redis key, then does the work


def claim_is_never_stranded() -> bool:
    ...                                  # a claimed key always comes with finished work
```

```text
Error: Invariant claim_is_never_stranded is violated.
State 2: <deliver() [task 1]: waits on redis SET dispatch:c1:t1 1 NX EX 600>
State 3: <I/O answers [task 1]: redis SET ... raised TimeoutError (injected, after the call ran)>
State 4: <deliver() resumes [task 1]: the task ended with the injected TimeoutError>
Replay it: tla-py model.py --replay 'init 0; start deliver 0; settle 1 !2; resume 1'
```

The Redis write landed, the reply timed out, and the claim was left behind forever.

### Things you can tell tla-py

| You write | It means |
| --- | --- |
| `tla.environment(obj)` | Every call on this object can pause and fail |
| `tla.bind(module, name=obj)` | Make your code use the stand-in |
| `@tla.max_calls(n)` | This action happens at most n times |
| `tla.peek(...)` | Read a stand-in's value inside a rule |
| `tla.clock` | Time only moves when tla-py moves it, so keys expire at a chosen moment |
| `--max-faults N` | How many calls may fail in one run (default 1; 0 turns failures off) |
| `--replay '<schedule>'` | Re-run one printed trace against your real code |

### Good to know

- Real code is checked by running it, not by translating it to TLA+. tla-py picks this for you.
- Your code has to behave the same way every time it runs the same steps. If it reads the real clock or random numbers, tla-py stops and tells you.
- Not supported yet: `async for`, an `await` inside `finally:`, and awaiting anything that isn't a declared stand-in. tla-py stops and names the line.

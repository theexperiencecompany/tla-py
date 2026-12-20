# tla-py

**tla-py finds the bugs your tests miss.**

A test checks one situation you thought of. tla-py checks *all* of them: every input, every
order of calls, every point where two things run at once. When something breaks, it shows you
the shortest list of steps that causes it.

## In one minute

You write normal Python, plus one function that says what must always be true:

```python
import asyncio

tickets = 1
sold = 0


async def buy() -> None:
    global tickets, sold
    if tickets > 0:
        await asyncio.sleep(0)  # say, waiting for the payment
        tickets -= 1
        sold += 1


def never_oversold() -> bool:
    return sold <= 1
```

tla-py tries every way two buyers can overlap:

```text
$ tla-py tickets.py
Error: Invariant never_oversold is violated.
State 2: <buy() [task 1]>              both buyers see 1 ticket left...
State 3: <buy() [task 2]>
State 4: <buy() resumes [task 1]>
State 5: <buy() resumes [task 2]>      ...so one ticket is sold twice
```

A test that calls `buy()` twice in a row would pass. The bug only shows when the two calls
overlap, and tla-py tries that for you.

## What you need to know

- **State** is any variable at the top of the file.
- **Actions** are your functions. tla-py calls them with every input and in every order.
- **Rules** are functions with no arguments that return `True` or `False`, like `never_oversold`.
- tla-py turns all this into [TLA+](https://lamport.azurewebsites.net/tla/tla.html), the language
  engineers at Amazon and Microsoft use to check distributed systems, and runs the official
  checker. You never have to read TLA+ yourself.

## Try it

```shell
pip install tla-python     # needs Java 11+
tla-py tickets.py
```

## Next

- [Quickstart](quickstart.md): your first model, step by step
- [Finding bugs](finding-bugs.md): checking a real library or app
- [Bugs found](bugs/index.md): real bugs tla-py found in popular Python libraries

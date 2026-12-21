# tla-py

**Find the bugs your Python tests miss.**

[Website](https://theexperiencecompany.github.io/tla-py/) · [Quickstart](https://theexperiencecompany.github.io/tla-py/quickstart/) · [Bugs found](https://theexperiencecompany.github.io/tla-py/bugs/)

A test checks one situation you thought of. tla-py checks all of them: every input, every order of calls, every moment two things run at once. When a rule breaks, it shows you the shortest list of steps that breaks it.

<p align="center">
  <a href="https://youtu.be/rVXncnRxSqE">
    <img src="docs/assets/demo-video.png" alt="Watch the 48-second tla-py demo on YouTube" width="720">
  </a>
  <br>
  <sub><a href="https://youtu.be/rVXncnRxSqE">Watch the 48-second demo on YouTube</a></sub>
</p>

## Example

Two people buy the last ticket at the same time:

```python
# tickets.py
import asyncio

tickets = 1
sold = 0


async def buy() -> None:
    global tickets, sold
    if tickets > 0:
        await asyncio.sleep(0)  # say, waiting for the payment
        tickets -= 1
        sold += 1


def never_oversold() -> bool:   # the rule: must always be True
    return sold <= 1
```

```text
$ tla-py tickets.py
Error: Invariant never_oversold is violated.
State 2: <buy() [task 1]>            tickets = 1, sold = 0
State 3: <buy() [task 2]>            tickets = 1, sold = 0
State 4: <buy() resumes [task 1]>    tickets = 0, sold = 1
State 5: <buy() resumes [task 2]>    tickets = -1, sold = 2
```

Both buyers saw one ticket left, so it was sold twice. Calling `buy()` twice in a row, as a test would, never shows this.

## Install

```shell
pip install tla-python     # needs Java 11+
tla-py tickets.py
```

Or give your coding agent this:

> Read https://theexperiencecompany.github.io/tla-py/llms.txt, then use tla-py to formally verify the Python code in this project. Show me each violation with the steps that cause it, and ask before you change any code.

## How it works

1. Variables at the top of your file are the **state**. Functions that change them are **actions**. Functions with no arguments that return `True` or `False` are **rules**.
2. tla-py turns the file into [TLA+](https://lamport.azurewebsites.net/tla/tla.html), a language for describing systems exactly, and runs TLC, the official TLA+ checker. You never need to read TLA+.
3. It also runs your real Python the same way and checks that both agree.

## What you can check

- **Plain functions:** round trips, parsers, formatters, edge cases.
- **Async code:** two requests at once, retries, races.
- **Real apps:** your code with Redis or a database, with crashes and timeouts injected.
- **Rules about time:** "every job eventually finishes".
- **TLA+ specs and proofs**, if you already write them.

## Learn more

| Page | |
|---|---|
| [Quickstart](https://theexperiencecompany.github.io/tla-py/quickstart/) | Your first model, step by step |
| [Finding bugs](https://theexperiencecompany.github.io/tla-py/finding-bugs/) | Scanning a library or an app |
| [Python support](https://theexperiencecompany.github.io/tla-py/python-support/) | Exactly what Python tla-py understands |
| [Parity with TLA-ts](https://theexperiencecompany.github.io/tla-py/parity/) | How it compares to the TypeScript version |

tla-py is the Python counterpart of [TLA-ts](https://github.com/aidenybai/tla-ts). MIT licence. To contribute, see [CONTRIBUTING.md](CONTRIBUTING.md).

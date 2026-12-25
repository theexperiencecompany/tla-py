# tla-py

**Find the bugs your Python tests miss.**

[Website](https://tla-py.com/) · [Quickstart](https://tla-py.com/quickstart/) · [Bugs found](https://tla-py.com/bugs/)

tla-py is formal verification for Python. A test checks one situation you thought of. tla-py checks all of them: every input, every order of calls, every moment two things run at once. When a rule you wrote can break, it shows you the shortest list of steps that breaks it.

https://github.com/user-attachments/assets/d60d6c3a-5ae3-462a-bff2-66d42147c9c9

## Install

```shell
pip install tla-python     # needs Java 11 or later
tla-py your_file.py
```

No Java? `pip install 'tla-python[manyan]'`, and the same command checks with [Manyan](https://github.com/soasme/manyan), a TLA+ checker written in C.

Or give your coding agent this:

> Read https://tla-py.com/llms.txt, then use tla-py to formally verify the Python code in this project. Show me each violation with the steps that cause it, and ask before you change any code.

## How it works

1. **Write a rule.** A plain Python function that returns `True` when things are right, like `never_oversold()`.
2. **Run tla-py.** It turns your file into [TLA+](https://lamport.azurewebsites.net/tla/tla.html), a language for describing systems exactly, and runs TLC, the official TLA+ checker, over every input and every order of calls. You never need to read TLA+.
3. **Get the steps.** If anything can make your rule return `False`, you get the shortest sequence of calls that does it. tla-py also runs your real Python the same way and checks both give the same answer.

## No rule yet? Start from your tests

```shell
tla-py bank.py --tests tests/test_bank.py
```

tla-py runs your tests once to see what they pass, and goes on from there. There is nothing to write, and your code needs no type hints.

- **Crashes:** it changes those inputs a little at a time and makes the calls in other orders.
- **Races:** it makes two of your async calls at once, and stops one part way, as a timeout would.

What it finds is listed as "worth a look", with a command to see it again. Only a rule you wrote can fail the check. To look for races, it runs async tests many times: add `--tests-once` if yours reach something that costs money. [More on this](https://tla-py.com/models/#inputs-from-your-tests)

## What you can check

- **Plain functions:** round trips, parsers, formatters, edge cases.
- **Async code:** two requests at once, retries, races.
- **Real apps:** your code with Redis or a database, with failures and timeouts injected.
- **Rules about time:** "every job eventually finishes".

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
…
State 2: <buy() [task 1]>
  tickets = 1
  sold = 0

State 3: <buy() [task 2]>
  tickets = 1
  sold = 0

State 4: <buy() resumes [task 1]>
  tickets = 0
  sold = 1

State 5: <buy() resumes [task 2]>
  tickets = -1
  sold = 2
…
```

Both buyers saw one ticket left, so it was sold twice. A test that calls `buy()` twice in a row never shows this.

Read more: [Quickstart](https://tla-py.com/quickstart/) · [Finding bugs](https://tla-py.com/finding-bugs/) · [Python support](https://tla-py.com/python-support/) · [Parity with TLA-ts](https://tla-py.com/parity/)

tla-py is the Python counterpart of [TLA-ts](https://github.com/aidenybai/tla-ts). It also checks TLA+ specs and proofs if you already write them. MIT licence. To contribute, see [CONTRIBUTING.md](CONTRIBUTING.md).

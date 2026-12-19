# tla-py

**Find the bugs your tests miss.** You write down a rule your code must always keep. tla-py tries every way your functions can be called, in every order, and shows you the shortest sequence of calls that breaks the rule.

Tests check the situations you thought of. tla-py checks the ones you didn't: two requests at the same time, a retry after a failure, a write that lands just before a timeout.

Here's a bank deposit with a hidden bug:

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

```text
$ tla-py deposit.py
Error: Invariant counts_every_deposit is violated.
State 1: <Initial predicate>
State 2: <read('alice')>
State 3: <read('bob')>
State 4: <write('alice')>
State 5: <write('bob')>     balance = 1
```

Both clients read the balance (0) before either writes it back, so one deposit is lost. Nobody wrote a test for that order. tla-py found it because it tries every order.

Under the hood, tla-py turns your Python into [TLA+](https://lamport.azurewebsites.net/tla/tla.html) and checks it with TLC, the official TLA+ checker. You never have to write or read TLA+ yourself.

```shell
pip install tla-python     # needs Java 11+; the command is tla-py
tla-py deposit.py
```

Next: [Quickstart](quickstart.md) · [Writing models](models.md) · [Async and real code](async-and-real-code.md)

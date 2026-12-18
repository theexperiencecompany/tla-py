# tla-py

**Formally verify Python with TLA+.** tla-py turns a Python module into a TLA+ spec and checks it with TLC, the official TLA+ model checker. It calls every action, with every argument, in every order, from every reachable state, and prints the shortest sequence of calls that breaks a rule you wrote down.

Tests check the paths you thought of. tla-py checks all of them, including the ones you didn't: two requests that interleave, a retry after a failure, a write that lands just before a timeout.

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

Both clients read 0 before either writes, so one deposit is lost. Nobody wrote that order down; tla-py found it by trying every order.

```shell
pip install tla-python     # needs Java 11+; the command is tla-py
tla-py deposit.py
```

Next: [Quickstart](quickstart.md) · [Writing models](models.md) · [Async and real code](async-and-real-code.md)

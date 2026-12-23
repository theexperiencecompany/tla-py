# Quickstart

In five minutes you will install tla-py, check a small Python file, read the bug it finds, fix it, and check it again.

## Install

tla-py checks with TLC, which needs Java 11 or later. Without Java, install `tla-python[manyan]` instead: tla-py then checks with [Manyan](https://github.com/soasme/manyan), a TLA+ checker written in C, and the commands stay the same. Only TLC's own options, such as `-simulate`, still need Java.

=== "pip"

    ```shell
    pip install tla-python
    ```

=== "uv"

    ```shell
    uv add --dev tla-python
    ```

=== "Docker (Java included)"

    ```shell
    docker run --rm -v "$PWD:/work" ghcr.io/theexperiencecompany/tla-py model.py
    ```

The first run downloads TLC v1.8.0 into `~/.cache/tla-py` and refuses the file if its checksum is wrong. To use your own copy of TLC, set `TLA2TOOLS_JAR` to its path.

### Without Java: Manyan

No Java? Install [Manyan](https://github.com/soasme/manyan), a TLA+ model checker written in C. tla-py uses it when there is no Java, and `--engine manyan` picks it when there is:

```shell
pip install 'tla-python[manyan]'
tla-py --engine manyan deposit.py
```

It checks the same translation and gives the same verdicts, traces and cross-check as TLC. See [`--engine`](cli.md#options-for-a-python-model) for what Manyan doesn't take.

## Write a file to check

Two clients each read a bank balance and write it back plus one. Save this as `deposit.py`:

```python
from typing import Literal

Client = Literal["alice", "bob"]

balance = 0
seen: dict[str, int | None] = {"alice": None, "bob": None}
done = {"alice": False, "bob": False}


def read(client: Client) -> None:
    if done[client] or seen[client] is not None:
        return
    seen[client] = balance


def write(client: Client) -> None:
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

tla-py reads three kinds of thing from it:

- **State:** the variables at the top, `balance`, `seen` and `done`.
- **Actions:** `read` and `write`, the functions that change the state. tla-py calls them with every argument their type allows (`"alice"` and `"bob"`), in every order.
- **A rule:** `counts_every_deposit`, a function with no arguments that returns `True` or `False`. It says that once both clients are done, the balance is 2. tla-py checks it after every step.

## Run it and read the failure

```text
$ tla-py deposit.py
…
Error: Invariant counts_every_deposit is violated.
…
State 2: <read('alice')>
  balance = 0
  seen = {'alice': 0, 'bob': None}
  done = {'alice': False, 'bob': False}

State 3: <read('bob')>
  balance = 0
  seen = {'alice': 0, 'bob': 0}
  done = {'alice': False, 'bob': False}

State 4: <write('alice')>
  balance = 1
  seen = {'alice': None, 'bob': 0}
  done = {'alice': True, 'bob': False}

State 5: <write('bob')>
  balance = 1
  seen = {'alice': None, 'bob': None}
  done = {'alice': True, 'bob': True}
…
```

- The first line names the rule that broke. "Invariant" is TLA+'s word for a rule that must hold in every state.
- Each state names the call that led to it, with its arguments, then the variables after it.
- Both clients read 0, so both wrote 1, and one deposit was lost.
- tla-py tries one step at a time, so this is the **shortest** list of calls that breaks the rule.

## Fix it and run again

Make `write` drop its value if someone else wrote since it read:

```python
def write(client: Client) -> None:
    global balance
    value = seen[client]
    if value is None:
        return
    seen[client] = None
    if balance != value:
        return            # someone wrote since we read: read again
    balance = value + 1
    done[client] = True
```

```text
$ tla-py deposit.py
…
Model checking completed. No error has been found.
…
```

A pass means the rule held for every order of calls, with the argument values tla-py tried. [Writing models](models.md) explains which values those are and how to choose them.

## Next

- [Writing models](models.md): the rules for state, actions and rules in detail.
- [Async and real code](async-and-real-code.md): requests that overlap, and code that talks to Redis or a database.
- [Finding bugs](finding-bugs.md): a method for scanning a whole codebase.

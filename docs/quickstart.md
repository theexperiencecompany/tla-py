# Quickstart

## Install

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

tla-py needs Java 11 or later to run TLC. On first use it downloads the pinned TLC release (v1.8.0) into `~/.cache/tla-py` and refuses it if its checksum differs. Set `TLA2TOOLS_JAR` to use your own copy.

## Check your first file

Save the deposit example from the [home page](index.md) as `deposit.py` and run:

```shell
tla-py deposit.py
```

tla-py reads the module, finds its state, actions and rules, translates it to TLA+, runs TLC, and checks TLC's answer against running the real Python.

## Read a failure

```text
Error: Invariant counts_every_deposit is violated.
State 1: <Initial predicate>
State 2: <read('alice')>
State 3: <read('bob')>
State 4: <write('alice')>
State 5: <write('bob')>     balance = 1
```

- The first line names the rule that broke.
- Each state names the call that produced it, with its arguments, and the state after it.
- The search is breadth first, so this is the **shortest** sequence of calls that breaks the rule.

## Fix it and run again

Make `write` drop a stale read instead of overwriting:

```python
def write(client: Literal["alice", "bob"]) -> None:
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
Model checking completed. No error has been found.
```

A pass means no rule broke for any order of calls within the values tla-py tried. [Writing models](models.md) explains which values those are and how to choose them.

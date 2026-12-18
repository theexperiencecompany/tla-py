# How it works

```mermaid
flowchart LR
    M["Python module"] --> T["Translate to TLA+"] --> C["TLC checks every reachable state"] --> V["Verdict"]
    M --> P["Run the real Python, same search"] --> V2["Verdict"]
    V --> A{"Same answer?"}
    V2 --> A
    A -->|yes| R["Report it"]
    A -->|no| B["tla-py bug: exit 4"]
```

1. **Read the model.** Module data is state, functions that change state are actions, zero-argument functions that change nothing are rules. Each parameter's type becomes the finite set of values to try.
2. **Translate.** Every Python value becomes a tagged TLA+ record, every function an operator over an environment, every expression stops at its first exception in Python's order. Python's semantics live in one TLA+ module, `PyRuntime.tla`.
3. **Check with TLC.** TLC searches breadth first from the initial states, fingerprints each new state so it is visited once, and checks every rule in every state. The first violation it finds is the shortest.
4. **Cross-check.** The same search runs on the real Python. If the two verdicts differ, tla-py reports its own bug and exits 4 rather than giving you an answer it can't vouch for. TLC's counterexample is also replayed on the real Python before it is printed.

## Real code

Application code that talks to Redis, databases or HTTP is checked by the second engine directly: it drives the real coroutines against in-memory stand-ins and replays each schedule from the start. See [Async and real code](async-and-real-code.md).

## Limits

- A pass is exhaustive **within the values and bounds** it was given, not a proof for every input.
- Code tla-py can't translate stops the run naming the construct and line; it is never approximated. `--explain` lists, per function, what can be checked and why not.
- Not yet supported: temporal properties (`eventually`, fairness), slices, string indexing and ordering, iterating sets, `async for`.

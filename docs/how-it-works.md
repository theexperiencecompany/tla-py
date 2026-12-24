# How it works

You don't need to know TLA+ to use tla-py. This page explains what happens when you run it, and why you can trust the answer.

## From your file to an answer

```mermaid
flowchart LR
    M["Your Python file"] --> T["Turned into TLA+"] --> C["TLC tries every<br/>possible order of calls"] --> V["Result"]
    M --> P["Same search, running<br/>your real Python"] --> V2["Result"]
    V --> A{"Do they agree?"}
    V2 --> A
    A -->|yes| R["You get the answer"]
    A -->|no| B["tla-py reports its own bug"]
```

1. **tla-py reads your file** and finds the state (the variables), the actions (the functions that change them) and the rules.
2. **It translates the file to TLA+**, a language built for describing every possible behaviour of a system.
3. **TLC, the official TLA+ checker, explores every state.** A state is one set of values for your variables. TLC starts from the first state, tries every action from every state it reaches, and remembers the states it has seen so it never repeats work. It checks your rules in every state.
4. **The first broken rule comes with the shortest path to it**, because TLC explores one step at a time: every state one step away, then every state two steps away, and so on.
5. **tla-py double-checks the answer** by running the same search on your real Python. If the two disagree, tla-py tells you it has a bug instead of giving you a wrong answer.

Code that talks to Redis, a database or a framework is checked by running it, not by translating it. See [Async and real code](async-and-real-code.md). There, tla-py doesn't try two orders of steps when nothing could tell them apart (see [Orders that can't matter](async-and-real-code.md#orders-that-cant-matter)).

## Why not just write tests?

A test checks one order of calls that you thought of. tla-py checks every order, including the ones you'd never think to write: two requests overlapping, a retry after a failure, a timeout after a write landed.

## Lists, dicts and sets in TLA+

In Python, `b = a` doesn't copy a list: `a` and `b` are two names for one list, and `b.append(1)` changes what `a` shows too. tla-py's TLA+ works the same way.

- Every list, dict and set lives in a table of objects, the same table class instances live in. A name holds a reference to its entry.
- Passing a list to a function, storing it in an object, or putting it in another list shares the entry. `append`, `x[k] = v` and `+=` change the entry, so every holder sees the change.
- `iter(x)` is an entry too. It remembers how far it has got, so `next()` and `for` loops pick up where the last one stopped.
- In async models, a task waiting at an `await` keeps its references, so it sees what other tasks change in the meantime.

After every step the table is tidied. Entries nothing refers to any more are dropped (what a waiting task holds counts as referred to), and the rest are numbered in a fixed order. So two states that differ only in where things sit in the table count as one state, and TLC counts exactly the states the Python search counts.

## Limits

- A pass means nothing broke **for the values and sizes tla-py tried** (see [Writing models](models.md#which-values-tla-py-tries)). It's not a proof for every possible input.
- If your file uses Python tla-py can't translate yet, it stops and names the line. It never guesses. Run `tla-py --explain file.py` to see what it can and can't check, and `--engine python` to check the file by running it directly.
- Not translated yet: looping over a set of two or more items (Python visits them in hash order) and objects in async models. [Python support](python-support.md) has the full list.

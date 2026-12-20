# How it works

You don't need to know TLA+ to use tla-py. This page is for when you're curious.

## The short version

```mermaid
flowchart LR
    M["Your Python file"] --> T["Turned into TLA+"] --> C["TLC tries every<br/>possible order of calls"] --> V["Result"]
    M --> P["Same search, running<br/>your real Python"] --> V2["Result"]
    V --> A{"Do they agree?"}
    V2 --> A
    A -->|yes| R["You get the answer"]
    A -->|no| B["tla-py reports its own bug"]
```

1. **tla-py reads your file** and finds the state, the actions and the rules.
2. **It translates it to TLA+**, a language built for checking every possible behaviour of a system.
3. **TLC, the official TLA+ checker, explores everything.** It starts from the beginning, tries every action from every state it reaches, and remembers states it has already seen so it never repeats work. It checks your rules in every state.
4. **The first broken rule it finds comes with the shortest path to it**, because it explores one step at a time.
5. **tla-py double-checks the answer** by running the same search on your real Python. If the two disagree, tla-py tells you it has a bug instead of giving you a wrong answer.

## Lists, dicts and sets

In Python, `b = a` doesn't copy a list: `a` and `b` are two names for one list, and `b.append(1)` changes what `a` shows too. tla-py's TLA+ works the same way. Every list, dict and set lives in a table of objects (the same table class instances live in), and a name holds a reference to its entry. Passing a list to a function, storing it in an object or putting it in another list shares the entry; `append`, `x[k] = v` and `+=` change the entry, so every holder sees the change. `iter(x)` is an entry too, which remembers how far it has got, so `next()` and `for` loops pick up where the last one stopped. Async models work the same way: a task that waits at an `await` keeps its references, so it sees what other tasks change meanwhile, and the tidying below counts what waiting tasks hold too.

After every step the table is tidied: entries nothing refers to any more are dropped, and the rest are numbered in a fixed order. So two states that differ only in where things sit in the table count as one state, and TLC counts exactly the states the Python search counts.

## Why not just write tests?

A test checks one order of calls that you thought of. tla-py checks every order, including the ones you'd never think to write: two requests overlapping, a retry after a failure, a timeout after a write landed.

## Limits

- A pass means nothing broke **for the values and sizes tla-py tried** (see [Writing models](models.md)). It's not a proof for every possible input.
- If your file uses Python tla-py can't translate yet, it stops and names the line. It never guesses. Run `tla-py --explain file.py` to see what it can and can't check.
- Not supported yet: rules about the future ("this eventually happens"), looping over a set of two or more items (Python visits them in hash order), objects in async models, and lambdas kept in a variable.

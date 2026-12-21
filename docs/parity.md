# Parity with TLA-ts

[TLA-ts](https://github.com/aidenybai/tla-ts) does for TypeScript what tla-py does for Python. If you know TLA-ts, this page shows what carries over. Ticked items are in a release.

**Checking code**

- [x] Translate the module to TLA+ and check it with TLC; print the shortest trace that breaks a rule
- [x] State, actions and rules read from plain code; an early return means the action isn't allowed (it is not a step)
- [x] Values per type: bools, small ints, strings, literals, lists, tuples, dicts, sets, `TypedDict`, `Enum`, optionals
- [x] Errors Python raises fail a check; `--strict-throws` fails on the model's own errors too
- [x] Deadlock checking (`--check-deadlock`)
- [x] Say which functions can't be checked and why (`--explain`)
- [x] Classes and objects (in models without async actions), data models (Pydantic, dataclasses, attrs) and decorated functions as checked code ([#7](https://github.com/theexperiencecompany/tla-py/pull/7))
- [ ] A separate model file that imports the code under test, translated to TLA+ end to end. Most of this works: functions and plain classes from the standard library and site-packages, iterators kept between calls (`iter()`, `next()`), functions, bound methods and lambdas as values, namedtuples, and `dict` subclasses with `__missing__`. Not yet: such a subclass with methods of its own, and C code with no pure-Python version

**Properties**

- [x] `always`: a rule over each step (the state before and after)
- [x] `eventually`, `always_eventually`, `eventually_always`, `leads_to`
- [x] Fairness: `fair`, `strong_fair`
- [x] State constraints: stop exploring past states a `constraint` rejects

**TLC and TLA+ specs**

- [x] Check a plain `Spec.tla` with its `Spec.cfg`
- [x] TLC's options: `-workers`, `-simulate`, `-depth`, `-dfid`, `-dump`, `-dumpTrace`, `-continue`, `-difftrace`, `-inv`, `-seed`, `-maxSetSize`, `-lncheck`, `-postCondition` and the rest (on a Python model some are refused; see the [CLI reference](cli.md#tlcs-options))
- [x] `--frame`: print the outline of the generated TLA+ (variables, actions, rules)
- [x] Check several files in one run

**Proofs and API**

- [x] Prove TLA+ modules with TLAPM (`tla-py tlapm Module.tla`)
- [x] Python API: `compile`, `check`, `prove`, `parse_module`, `parse_config`, `format_value`

**Python semantics** (TLA-ts models all of ECMAScript; these are the Python equivalents)

- [x] Library and built-in method calls (`str` and `list` methods, logging, `math`, `datetime`)
- [x] Lists, dicts and sets shared between names, objects and calls, changed in place, in async models too
- [x] Slices, string indexing and ordering, floats, and `float()` of a string read exactly as CPython reads it
- [x] Iterating sets; a set of two or more items needs `--engine python`, since Python visits it in hash order
- [x] `await` inside `finally`, `super()`
- [x] `async for` over the module's own async generators, in translated code

**Beyond TLA-ts**

- [x] `async def`: every `await` is a point where another call can run (TLA-ts skips async functions)
- [x] Real application code against Redis and database stand-ins, with injected I/O failures, logical time and trace replay
- [x] Every answer double-checked by running the real Python

Out of scope: a browser playground. TLA-ts runs in the browser; tla-py needs Java for TLC.

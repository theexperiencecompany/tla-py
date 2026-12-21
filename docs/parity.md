# Parity with TLA-ts

What [TLA-ts](https://github.com/aidenybai/tla-ts) supports, and where tla-py stands. Ticked items are released.

**Checking code**

- [x] Translate the module to TLA+ and check it with TLC; print the shortest trace that breaks a rule
- [x] State, actions, invariants and checks read from plain code; guards (an early return is not a step)
- [x] Values per type: bools, small ints, strings, literals, lists, tuples, dicts, sets, `TypedDict`, `Enum`, optionals
- [x] Interpreter errors fail a check; `--strict-throws` fails the model's own errors too
- [x] Deadlock checking (`--check-deadlock`)
- [x] Say which functions can't be checked and why (`--explain`)
- [x] Classes and objects (in models without async actions), data models (Pydantic, dataclasses, attrs) and decorated functions as checked code ([#7](https://github.com/theexperiencecompany/tla-py/pull/7))
- [ ] Separate model files that import the code under test, translated to TLA+ end to end: functions and plain classes from the standard library and site-packages translate from their source, and so do iterators kept between calls (`iter()`, `next()`) and functions and bound methods as values (`write = parts.append`); and so do lambdas kept as values (`f = lambda x: x + n`, a lambda passed to a function, `pattern.sub(function, text)`); and so do namedtuples (`collections.namedtuple`, `typing.NamedTuple`: fields, unpacking, `_replace`, `isinstance`) and `dict` subclasses with `__missing__`; such a class that defines methods of its own, and C code with no pure-Python version, don't yet

**Properties**

- [x] `always`: a rule over each step (the state before and after)
- [x] `eventually`, `always_eventually`, `eventually_always`, `leads_to`
- [x] Fairness: `fair`, `strong_fair`
- [x] State constraints: stop exploring past states a `constraint` rejects

**TLC and TLA+ specs**

- [x] Check a plain `Spec.tla` with its `Spec.cfg`
- [x] TLC's options: `-workers`, `-simulate`, `-depth`, `-dfid`, `-dump`, `-dumpTrace`, `-continue`, `-difftrace`, `-inv`, `-seed`, `-maxSetSize`, `-lncheck`, `-postCondition` and the rest
- [x] `--frame`: print the outline of the generated TLA+ (variables, actions, invariants)
- [x] Check several files in one run

**Proofs and API**

- [x] Prove TLA+ modules with TLAPM (`tla-py tlapm Module.tla`)
- [x] Python API: `compile`, `check`, `prove`, `parse_module`, `parse_config`, `format_value`

**Python semantics** (TLA-ts models all of ECMAScript; the Python equivalent)

- [x] Library and built-in method calls (`str` and `list` methods, logging, `math`, `datetime`)
- [x] Lists, dicts and sets shared between names, objects and calls, changed in place, in async models too
- [x] Slices, string indexing and ordering, iterating sets, floats, and `float()` of a string read exactly as CPython reads it
- [x] `await` inside `finally`, `super()`
- [x] `async for` over the module's own async generators, in translated code

**Beyond TLA-ts**

- [x] `async def`: every `await` is a point where another call runs (TLA-ts skips async functions)
- [x] Real application code against Redis and database stand-ins, with injected I/O failures, logical time and trace replay
- [x] Every verdict cross-checked against running the real Python

Out of scope: a browser playground (TLA-ts runs in the browser; tla-py needs a Java runtime for TLC).

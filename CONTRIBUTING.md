# Contributing

Run the tests and the fuzz lanes before opening a pull request:

```shell
uv run --group dev pytest -q
uv run python -m tests.fuzz.run 0 500 fuzz-out   # every non-"agree" line in fuzz-out/results.tsv is a bug
uv run python -m tests.fuzz.run 0 100 fuzz-async async   # async models; "refused" means both engines refused
uv run python -m tests.fuzz.run 0 100 fuzz-env env       # stand-in models with faults, against desugared twins that TLC checks
uv run python -m tests.fuzz.run 0 100 fuzz-objects objects   # classes, dataclasses, Enums, keywords, decorators
uv run python -m tests.fuzz.run 0 100 fuzz-heap heap         # lists, dicts and sets shared between names and calls
uv run python -m tests.fuzz.run 0 100 fuzz-heap-async heap-async   # the same, in async actions that await while they hold one
uv run python -m tests.fuzz.run 0 500 fuzz-props props   # models with properties, fairness and constraints; props-async too
uv run python -m tests.fuzz.run 0 500 fuzz-orders orders   # async models with every order of steps, and with those that can't matter skipped
uv run python -m benchmarks.bench out.json [models...] --pause 3   # TLC's time per phase, checked against Python
uv run python -m benchmarks.bench --compare before.json out.json   # before/after table
```

Every bug fix ships a test that failed before it. A change to the TLA+ translation must keep every fuzz lane agreeing with the Python engine.

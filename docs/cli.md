# CLI reference

```shell
tla-py [options] model.py
tla-py --explain file.py [file.py ...]
```

| Option | Meaning |
| --- | --- |
| `--strict-throws` | Fail on errors the model raises itself too, not only interpreter errors |
| `--check-deadlock` | Fail on a state where no action changes state |
| `--max-states N` | Stop after N distinct states (exit 2: the search is incomplete) |
| `--max-tasks N` | Async calls in flight at once (default 2) |
| `--max-faults N` | Injected I/O failures per behaviour (default 1; 0 turns faults off) |
| `--max-clock-steps N` | Times logical time may jump to the next expiry (default 1) |
| `--replay SCHEDULE` | Run one printed schedule against the real code, then stop |
| `--engine tlc\|python` | `tlc` translates to TLA+ and checks with TLC (default); `python` runs the Python directly |
| `--no-cross-check` | With `--engine tlc`, skip checking TLC's verdict against Python |
| `--emit-tla DIR` | Write the TLA+ module, its config and TLC's output to DIR |
| `--explain` | Print, as JSON, which functions can be checked and why not; no check |

## Environment

| Variable | Meaning |
| --- | --- |
| `TLA2TOOLS_JAR` | Use this TLC jar instead of downloading the pinned release |
| `TLA_PY_CACHE_DIR` | Where the downloaded TLC jar is kept (default `~/.cache/tla-py`) |
| `TLA_PY_WORKERS` | Worker threads of the second, parallel TLC that a run longer than two seconds also starts (default: the idle cores, up to 8; `1` turns it off). Its pass ends the run sooner; any other verdict is left to the one-worker run, so results never change |

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | No rule broke |
| 2 | Stopped at `--max-states`; the search is incomplete |
| 3 | The module uses Python tla-py can't translate |
| 4 | TLC's verdict disagrees with running the Python: a tla-py bug |
| 5 | TLC couldn't run (no Java) |
| 11 | A deadlock was reached (`--check-deadlock`) |
| 12 | An invariant or check failed |

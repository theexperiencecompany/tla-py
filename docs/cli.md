# CLI reference

Every way to run `tla-py`, every option, and what each exit code means.

```shell
tla-py [options] model.py
tla-py [TLC options] Spec.tla
tla-py [options] a.py b.py Spec.tla 'specs/*.tla'
tla-py tlapm [tlapm options] Module.tla
tla-py --explain file.py [file.py ...]
```

| Form | What it does |
| --- | --- |
| `tla-py model.py` | Turns the Python model into TLA+, checks it with TLC and cross-checks the verdict against running the Python |
| `tla-py Spec.tla` | Checks a plain TLA+ spec with the `Spec.cfg` next to it, exactly as TLC would |
| `tla-py tlapm Module.tla` | Proves the theorems of a TLA+ module with TLAPM |

A file whose name ends in `.py` is a Python model. Any other name is a TLA+ spec: `tla-py Counter`, `tla-py Counter.tla` and `tla-py Counter.cfg` check the same spec. A quoted glob such as `'specs/*.tla'` expands to every match, in sorted order. Options can come before or after the files.

With more than one file, tla-py prints `Checking <file>` before each one (`Checking Counter.tla with Counter.cfg` for a spec) and exits with the first code that isn't 0.

If tla-py finds neither actions nor rules in a Python model, it exits with code 3 unless you requested a deadlock check. Define actions and rules at module level. A rule alone can check the initial states, and an action alone can expose a runtime error.

After a successful cross-check, tla-py also names actions that never changed state in the Python search. This warning does not change the exit code. Simulations and `--no-cross-check` runs have no Python search to report on.

## Options for a Python model

| Option | Meaning |
| --- | --- |
| `--strict-throws` | Fail on errors the model raises itself too, not only interpreter errors |
| `--check-deadlock` | Fail on a state where no action changes state |
| `--max-states N` | Stop after N distinct states (default 1,000,000; exit 2: the search is incomplete). For async code with a Redis stand-in, tla-py then looks further for bugs by [skipping orders](async-and-real-code.md#skipping-orders-that-shouldnt-matter) |
| `--class NAME` | Check only this class of the file (see [Checking a class](models.md#checking-a-class)) |
| `--tests PATH` | Run these pytest tests first, and check the code with what they call it with (see [Inputs from your tests](models.md#inputs-from-your-tests)); for async code, also look for [races no rule was written for](async-and-real-code.md#races-found-from-your-tests-with-no-rule-written); repeat it for more |
| `--tests-once` | With `--tests`, run them only once: don't look for races, which runs them again many times (see [when to use it](async-and-real-code.md#good-to-know)) |
| `--max-tasks N` | Async calls in flight at once (default 2) |
| `--max-faults N` | Injected I/O failures per behaviour (default 1; 0 turns faults off) |
| `--max-clock-steps N` | Times logical time may jump forward, to a key's expiry or a timeout (default 1) |
| `--replay SCHEDULE` | Run one printed schedule against the real code, then stop |
| `--skip-orders` | Leave out orders of async steps that shouldn't change any result: a much smaller search, whose pass is weaker (see [Skipping orders](async-and-real-code.md#skipping-orders-that-shouldnt-matter)) |
| `--every-order` | Let a framework's own tasks run in any order too, not only in asyncio's first-in, first-out order (a much larger search) |
| `--crashes` | Report any exception an action ends with that the model doesn't expect, even with no rules (runs the Python directly) |
| `--expect EXCEPTION` | With `--crashes`, an exception actions may end with: a builtin, a name in the model, or `module.Class`; repeat it for more |
| `--engine tlc|manyan|python` | How to check. By default TLC checks a translation to TLA+, or [Manyan](https://github.com/soasme/manyan) does when there is no Java (`pip install 'tla-python[manyan]'`); a model neither can check is checked by running the Python directly, and the run says so. The same goes when TLC can't be downloaded. CI that needs TLC's verdict should pass `--engine tlc`. `tlc` and `manyan` stop with exit code 3 instead; `python` always runs the Python directly |
| `--no-cross-check` | With `--engine tlc` or `manyan`, skip checking the checker's verdict against Python |
| `--emit-tla DIR` | Write the TLA+ module, its config and TLC's output to DIR |
| `--frame` | Print the outline of the model's TLA+ before the check (see below) |
| `--explain` | Print, as JSON, which functions can be checked and why not; no check |

### `--engine manyan`

Manyan is a TLA+ model checker written in C. It reads the module tla-py writes for TLC, so a model gets the same verdict, the same shortest trace and the same cross-check against the Python. The differences:

- Only `-workers` and `-deadlock` of TLC's options apply; any other stops the run with exit 1. A model with `-simulate` or a TLC-only option stays on `--engine tlc`.
- tla-py finds `manyan` beside its own Python (where `pip` puts it), else on `PATH`; `TLA_PY_MANYAN` names the binary instead.
- With more than one worker (`-workers N`), `--max-states` is approximate: a run can pass the bound, with Manyan by a level or more (its workers read the count as it stood when their level began) and with TLC's own workers by a few states. The verdict is still "Stopped at the state bound".
- Like TLC's, Manyan's output is kept in the cache folder and an unchanged model reads it back.

### `--frame`

`--frame` prints a short TLA+ module named `Frame` and its configuration before the check: the state variables and their first values, each action with the values each argument ranges over, and the rules checked.

```text
$ tla-py bank.py --frame
---- MODULE Frame ----
VARIABLES balances
vars == <<balances>>
Init ==
  /\ balances = [alice |-> 2, bob |-> 2]
Next ==
  \/ \E source \in {"alice", "bob"}, target \in {"alice", "bob"}, amount \in {-3, -2, -1, 0, 1, 2, 3} : transfer(source, target, amount)
Spec == Init /\ [][Next]_vars
no_overdraft == TRUE
====
SPECIFICATION Spec
INVARIANTS
  no_overdraft
CHECK_DEADLOCK FALSE
Checking bank.py: 1 state variables, 1 actions, 1 invariants and checks, 1 initial states.
…
```

It is an outline to read, not the module TLC checks: `--emit-tla DIR` writes that one.

## TLC's options

TLC's own options pass through. A TLA+ spec takes every one of them, just as TLC does. A Python model takes the ones that leave tla-py able to read TLC's verdict and cross-check it against the Python; the others stop the run with exit 1 and the reason. To use those on a Python model anyway, write its translation with `--emit-tla DIR` and check `DIR/TlaPyModel.tla` as a spec.

| Option | Meaning | Python model |
| --- | --- | --- |
| `-workers N|auto` | Worker threads (TLC's default 1; `auto` uses every core) | Sets the parallel TLC raced against the one-worker run; the verdict and its cross-check are unchanged |
| `-simulate [file=X,num=Y]`, `-generate` | Random behaviours instead of every state; `num` caps the traces | Runs as a simulation: a trace it finds is still replayed on the real Python, but nothing is cross-checked, and a pass says it is not a proof |
| `-depth N` | Length of each simulated trace (default 100) | Passed on |
| `-seed N`, `-aril N` | Seed of the simulation | Passed on |
| `-deadlock` | Don't check for deadlocks | Already the default; contradicts `--check-deadlock` |
| `-maxSetSize N` | Largest set TLC enumerates | Passed on |
| `-lncheck default|final|off` | When to check liveness | Passed on |
| `-dump [dot,...] FILE` | Write every reachable state, or the state graph | Passed on; states are in tla-py's encoding. Runs one TLC |
| `-dumpTrace FORMAT FILE` | Write the error trace in a format | Passed on; runs one TLC |
| `-userFile FILE` | Log the spec's printed output | Passed on; runs one TLC |
| `-fp N`, `-fpbits N`, `-fpmem X` | Fingerprint settings | Passed on |
| `-checkpoint MIN`, `-cleanup`, `-debug`, `-gzip`, `-modelcheck`, `-terse` | TLC housekeeping | Passed on |
| `-noGenerateSpecTE`, `-noTE`, `-noGenerateSpecTEBin`, `-noTEBin`, `-nowarning` | Skip the trace files, warnings | tla-py already sets these |
| `-config FILE` | Read this configuration instead of `Spec.cfg` | Refused: tla-py writes the configuration |
| `-continue` | Keep going after a violation | Refused: tla-py stops at the first broken rule to replay it |
| `-inv EXPR`, `-invlevel N`, `-postCondition MOD!OP` | Check a TLA+ formula | Refused: write the rule as a Python function |
| `-dfid N` | Depth-first, iterative deepening | Refused: the cross-check compares a breadth-first search |
| `-difftrace`, `-view`, `-tool` | Change how TLC prints states | Refused: tla-py reads TLC's full states |
| `-coverage MIN`, `-debugger`, `-generateSpecTE`, `-teSpecOutDir`, `-loadTrace`, `-metadir`, `-recover`, `-messagesAsErrors`, `-suppressMessages` | Work on the TLA+ itself | Refused |

## Proofs: `tla-py tlapm`

If you write TLA+ proofs, `tla-py tlapm Module.tla` checks them with the official [TLAPM](https://proofs.tlapl.us), the TLA+ proof manager.

The first run downloads a pinned TLAPM build for your platform (about 50 MB, checksum-verified) into tla-py's cache. TLAPM brings its own provers (Z3, Zenon, Isabelle, LS4). Builds exist for macOS on Apple silicon and for Linux on x86-64 and ARM. Elsewhere, install TLAPM yourself and point `TLA_PY_TLAPM` at it.

Upstream publishes TLAPM 1.6 only as a pre-release that it rebuilds in place. So tla-py downloads its own byte-for-byte copy of one build, from its [`tlapm-1.6.0-20261218`](https://github.com/theexperiencecompany/tla-py/releases/tag/tlapm-1.6.0-20261218) release.

```text
$ tla-py tlapm --threads 1 Proved.tla
…
File "./Proved.tla", line 1, character 1 to line 21, character 4:
[INFO]: All 6 obligations proved.
```

It takes these tlapm options, as TLA-ts does: `--threads N`, `--method M`, `--solver CMD`, `--smt-logic L`, `--stretch F`, `-I DIR`, `-k`, `-N`, `--noproving`, `--summary`, `--strict`, `--toolbox START END`, `--line N`, `--printallobs`, `--cache-dir DIR`, `--nofp`, `--nofpl START END`, `--safefp`, `--cleanfp`, `--usefp FILE`, `--noflatten`, `--debug FLAGS` and `--version`. Any other option stops the run with exit 1.

| Code | Meaning |
| --- | --- |
| 0 | Every obligation was proved |
| 1 | An option isn't supported, or no module is named |
| 2 | An option is unknown to tlapm or has a bad argument |
| 3 | An obligation failed |
| 5 | TLAPM couldn't be downloaded or started |
| 10, 11, 12 | With `--strict`: an obligation failed; a proof is missing or omitted; the selected lines hold no obligation |

## Environment

| Variable | Meaning |
| --- | --- |
| `TLA2TOOLS_JAR` | Use this TLC jar instead of downloading the pinned release |
| `TLA_PY_MANYAN` | Use this `manyan` binary with `--engine manyan` instead of the one installed with tla-py |
| `TLA_PY_TLAPM` | Use this tlapm binary instead of downloading the pinned release |
| `TLA_PY_CACHE_DIR` | Where the downloaded TLC jar and TLAPM, and TLC's kept output, are stored (default `~/.cache/tla-py`) |
| `TLA_PY_TLC_CACHE` | `0` runs TLC on every check. By default TLC's output is kept, keyed by a hash of the generated modules, the TLC and JVM options, the TLC jar and the Java runtime, and an unchanged model reads it back instead of starting TLC; its trace is still replayed on the real Python. Nothing is evicted: delete `tlc-results` in the cache folder to clear it |
| `TLA_PY_WORKERS` | Worker threads of the second, parallel TLC that a run longer than two seconds also starts (default: the idle cores, up to 8; `1` turns it off). Its pass ends the run sooner; any other verdict is left to the one-worker run, so results never change. `-workers` sets the same for one run |

## Exit codes of a check

A Python model and a TLA+ spec share TLC's codes where they mean the same thing.

| Code | Meaning |
| --- | --- |
| 0 | No rule broke |
| 1 | The command line is wrong, or a TLC option doesn't apply to a Python model |
| 2 | Python model: stopped at `--max-states`; the search is incomplete |
| 3 | Python model: nothing to check, or code tla-py can't translate or run |
| 4 | Python model: TLC's verdict disagrees with running the Python, a tla-py bug |
| 5 | TLC couldn't run (no Java), or with `--engine manyan`, Manyan couldn't |
| 10 | Spec: an assumption is violated |
| 11 | A deadlock was reached |
| 12 | Python model: a rule, a check or an `@tla.always` rule failed, or, with `--crashes`, an action raised an exception it doesn't expect. Spec: an invariant or action property is violated |
| 13 | A property about the future (`@tla.eventually` and the rest; in a spec, a liveness property) is violated |
| 14 | Spec: an `Assert` failed |
| 75, 76, 77 | Spec: evaluating the spec, a safety property or a liveness property failed |
| 150 | Spec: it doesn't parse |
| 151 | Spec: its configuration doesn't parse or can't be read |
| 255 | Spec: any other TLC error |

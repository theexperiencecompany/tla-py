# Finding bugs

This page is the method for scanning a codebase with tla-py, by hand or with a team of agents.
The steps are written so that a small model can follow them and still produce checks you can
trust.

## The idea

Don't guess where the bugs are. List every function, apply a fixed set of generic properties to
each one, try every short input built from characters that tend to break code, and let tla-py
report what fails. You supply the properties and the inputs. tla-py tries every combination and
prints the shortest input that breaks a rule.

## Commands

```bash
pip install tla-python                                       # needs Java 17+ on PATH

grep -rnE "^(async )?def [a-z]" src/ > inventory.md          # 1. list every public function
cp model_template.py checks/<function>/model.py              # 2. one model per function (template below)
tla-py checks/<function>/model.py                            # 3. check it with TLC
tla-py --engine python checks/<function>/model.py            #    or run the Python, if TLC can't translate it
tla-py --explain checks/<function>/model.py                  # 4. why a function can't be translated
```

## The template

```python
"""<function> <property>, over every short adversarial input."""

from typing import Literal

from yourpackage.module import function       # the real code, unchanged

given = ""
result: object = None
error = ""


def run(chars: list[Literal["a", " ", "\n", "<", "/", "%"]]) -> None:
    global given, result, error
    given = "".join(chars)
    try:
        result = function(given)
        error = ""
    except ValueError as documented:            # only the exceptions the code documents
        result, error = None, f"documented:{type(documented).__name__}"
    except Exception as other:                  # anything else is a finding
        result, error = None, f"{type(other).__name__}: {other}"


def no_unexpected_crash() -> bool:
    return not error or error.startswith("documented:")
```

`list[Literal[...]]` makes tla-py try every sequence up to 3 long, so 6 characters give 259
inputs. Add one invariant for each property that applies.

### Inputs

| Kind | Values |
|---|---|
| Strings | Join `list[Literal[...]]` over an alphabet of about 6 characters. Use several models for a bigger alphabet. Always useful: `" "`, `"\t"`, `"\n"`, `"\\"`, `"/"`, `"."`, `"%"`, `"'"`, `'"'`, `"é"`, `"\ufeff"`, `"\x00"`. |
| Syntax | Add the characters the function treats specially. Markdown: `` * _ ` [ ] ``. HTML: `< > & "`. URLs: `/ ? # % & =`. Cron: `* / , -`. JSON: `{ } " \`. |
| Ints | `Literal[-1, 0, 1, 2, 59, 60, 99, 100, 1000, 1024, 2**31, 2**53]` |
| Floats | `Literal[0.0, -0.0, 0.1, 0.5, 1.5, 2.5, 1e-7, 1e21]` |
| Times | Build from `Literal` parts: months 1, 2, 3, 10, 12; days 28-31; hours 0, 1, 2, 23; zones UTC, `Asia/Kolkata`, `America/New_York`, `Australia/Lord_Howe`, `Pacific/Kiritimati`. |
| Records | Annotate with the dataclass, TypedDict or Pydantic model. tla-py builds every combination of its fields and respects field limits. |
| Two users | Keep two user ids in the model's state for permission checks. |

## The properties

Apply every property that fits a function.

| | Property | Applies to | Invariant |
|---|---|---|---|
| P1 | No crash | everything | only documented exceptions escape |
| P2 | Round trip | format/parse, encode/decode, dump/load, to_x/from_x | `back(forth(x)) == x` |
| P3 | Idempotent | normalise, clean, strip, sanitise, canonicalise, truncate | `f(f(x)) == f(x)` |
| P4 | Output contract | anything whose result is documented or typed | the stated condition: max length, allowed characters, sorted, unique, valid syntax |
| P5 | Agreement | two implementations of one thing: C and pure Python, sync and async, two copies of a rule | `a(x) == b(x)` |
| P6 | Ordering | limits, tiers, prices, priorities, dates | a bigger input never gives a smaller answer where it shouldn't |
| P7 | Every case handled | every branch on an enum, status, role or platform | each value gets an intended answer |
| P8 | State machine | status fields | only the allowed transitions; nothing leaves a terminal state |
| P9 | Permission | anything that takes a user and returns or changes data | user B never reads or changes user A's data |
| P10 | Escaping | anything that builds Markdown, HTML, chat formatting, SQL, URLs, shell or prompts | the user's text comes back as text, never as markup |
| P11 | Time | dates, zones, durations, recurrence, cron | DST days, month ends and leap days are right; a stored time round-trips |
| P12 | Money | prices, credits, counts, percentages | exact sums; never below zero or over the cap; shown equals charged |
| P13 | Purity | anything that looks pure | the same output twice; the input isn't changed |

For races and failure paths in stateful code, see [Async and real code](async-and-real-code.md).

## Order of work

1. List every public function in the folder you are scanning.
2. For each function, write down which properties apply. A function that only calls a
   database or an API is "skip: I/O only".
3. Write one model with every applicable invariant, and run it.
4. A pass with fewer than about 20 distinct states proves little. Widen the inputs.
5. Every 10 functions, break an invariant on purpose (`return False`) and confirm tla-py reports
   it. A setup that can't fail proves nothing.
6. Spend at most 15 minutes on one function, then move on and write down why you stopped.
7. For code built on a framework (an agent SDK, a graph runner), check the framework call itself
   with `--engine python --max-tasks 1 --max-faults 0`. A framework's own tasks keep asyncio's
   first-in, first-out order (`--every-order` tries every order). Threads are refused, so use the
   async path. Declare any library cache your rule reads with `tla.state(...)`. See
   [Checking a framework](async-and-real-code.md#checking-a-framework).

## When a violation is a bug

A violation counts as a bug only when all six hold:

1. tla-py's output shows the input and the wrong result.
2. Calling the function directly with that input gives the same wrong result.
3. Something states the right behaviour: a docstring, a comment, a test, a doc page, a spec or
   RFC, the type, or the function's own inverse. Quote it.
4. A real caller can pass that input, through user text, an API, stored data or a model's output.
5. Nobody has reported it yet: search the issues and the changelog.
6. A small fix makes the same model pass.

Otherwise, record it as rejected, with the reason. Zero bugs is a valid result; a weak report is
not.

## Write-up

One page per bug, in this order:

1. **The bug**: what a user does and what they get, and the version you checked.
2. **The model**: the model file, verbatim.
3. **What tla-py found**: tla-py's output, verbatim.
4. **The fix**: the patch and its size (`+N −M`). After the fix, the same model finds no
   violation.

## Scanning with several agents

Split the work by folder: one agent per folder, and never two agents on the same folder. Give each
agent the same prompt, changing only the folder and its name:

```text
Scan <folder> for bugs with tla-py. Follow https://theexperiencecompany.github.io/tla-py/finding-bugs/
exactly: list every function, apply every property that fits, use the template and inputs,
prove the setup can fail every 10 functions, and report only violations that meet all six
conditions. Never change the code under check. Write results to findings/<name>.md: the counts,
one entry per bug in the write-up format, the rejected list, and anything you could not check
with the reason.
```

- Run the checks on a machine with spare cores, not a laptop in use. Wait while the 1-minute
  load is above the core count.
- Each agent works in its own checkout, so a temporary fix it tests never touches anyone
  else's files.
- When every agent has finished, merge the `findings/*.md` files and remove duplicates.

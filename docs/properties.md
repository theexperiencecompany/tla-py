# Properties

A rule from [Writing models](models.md) says a bad state is never reached: "the balance is never negative". Some promises are about the future instead: "every job eventually finishes", "a message is eventually delivered". Tests can't check these, because a test always stops. tla-py can, with the decorators on this page.

## The shortest example: a job that must finish

```python
from typing import Literal

import tla_py as tla

status: Literal["queued", "running", "done"] = "queued"


def start() -> None:
    global status
    if status != "queued":
        return
    status = "running"


def finish() -> None:
    global status
    if status != "running":
        return
    status = "done"


@tla.eventually
def finishes() -> bool:
    return status == "done"
```

Every path through `start` and `finish` ends in `"done"`. The run still fails:

```text
$ tla-py job.py
…
Error: Temporal property finishes was violated.
Error: The following behavior constitutes a counter-example:
State 1: <Initial predicate>
  status = 'queued'
State 2: <start()>
  status = 'running'
State 3: Stuttering
```

`Stuttering` means nothing happens ever again. Nothing in the file says that `finish` is ever called, so a job that starts and then sits forever is a legal run.

## Fairness: say which actions are sure to happen

An action is *fair* when the system promises to run it whenever it can. Mark both actions `@tla.fair` and the run passes, with 3 distinct states. Mark only `finish` and it fails at `State 2: Stuttering`, right after the start, because nothing promises that `start` is ever called.

Mark an action fair only where the real system makes that promise. A scheduler that retries makes it. A user who may never click doesn't.

## All the decorators

| Decorator | The function must… |
| --- | --- |
| `@tla.eventually` | return `True` at some point |
| `@tla.always_eventually` | return `True` again and again, forever |
| `@tla.eventually_always` | return `True` from some point on, forever |
| `@tla.leads_to(other)` | be followed by `other` returning `True`, every time it returns `True` |
| `@tla.always` | return `True` for every step; it takes the state before the step |
| `@tla.fair`, `@tla.strong_fair` | (on an action) be run when it can be; see below |
| `@tla.constraint` | return `True` for every state the search goes on from |

A decorated function takes no parameters, except `@tla.always`, which takes one. It reads the state and returns a bool. If it raises an error from Python itself, the check fails, as it does for a rule.

## Strong fairness: an action that keeps being switched off

`@tla.fair` covers an action that, from some point on, can run without a break. It doesn't cover one that other steps keep switching off:

```python
from typing import Literal

import tla_py as tla

server: Literal["up", "down"] = "up"
is_sent = False


@tla.fair
def flap() -> None:
    global server
    server = "down" if server == "up" else "up"


@tla.fair
def send() -> None:
    global is_sent
    if server == "down" or is_sent:
        return
    is_sent = True


@tla.eventually
def delivers() -> bool:
    return is_sent
```

```text
$ tla-py flap.py
…
Error: Temporal property delivers was violated.
Error: The following behavior constitutes a counter-example:
State 1: <Initial predicate>
  server = 'up'
  is_sent = False
State 2: <flap()>
  server = 'down'
  is_sent = False
Back to state 1: <flap()>
```

`Back to state 1` means the run loops forever: the server flaps up and down, and `send` is never called. Mark `send` `@tla.strong_fair` and the run passes. Strong fairness promises the call when the action can run again and again, even with breaks in between.

### Fairness can get slow

Fairness applies to each list of arguments separately: `@tla.fair` on `send(to: Literal["a", "b"])` makes `send("a")` and `send("b")` each fair. Each one is a separate condition for TLC to track, and the check slows down quickly as they add up, strong ones most of all. 18 strongly fair conditions (three actions with six argument lists each) took TLC 236 s on a 495-state model. So narrow parameter types to the values that matter, and use `@tla.fair` where it is enough.

On an `async def`, `@tla.fair` covers starting the call with each argument list, resuming each of its tasks, and, for real application code, answering the I/O its tasks wait on. Time passing is never fair.

## Repeating and settling

```python
from typing import Literal

import tla_py as tla

light: Literal["red", "green"] = "red"


@tla.fair
def toggle() -> None:
    global light
    light = "green" if light == "red" else "red"


@tla.always_eventually
def turns_green() -> bool:
    return light == "green"


@tla.eventually_always
def stays_green() -> bool:
    return light == "green"
```

`turns_green` holds, because the light is green again and again. `stays_green` fails, with the toggle looping back to state 1, because the light never settles on green.

## One state leads to another

`@tla.leads_to` takes a second function, which can be a private helper. Add this to the job model, with both actions fair:

```python
def _is_done() -> bool:
    return status == "done"


@tla.leads_to(_is_done)
def is_running() -> bool:
    return status == "running"
```

The run passes: every state where the job is running is followed by one where it is done. Without fairness it fails, stuck in the running state.

## A rule about each step

An `@tla.always` function takes one parameter, the state before the step. It reads the state after the step from the module as usual:

```python
from typing import Literal

import tla_py as tla

count = 0


def step(by: Literal[1, 2]) -> None:
    global count
    if count < 4:
        count += by


def reset() -> None:
    global count
    if count == 5:
        count = 0


@tla.always
def never_decreases(before: tla.Before) -> bool:
    return count >= before.count
```

```text
$ tla-py step_rule.py
…
Error: Action property never_decreases is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  count = 0
State 2: <step(1)>
  count = 1
State 3: <step(2)>
  count = 3
State 4: <step(2)>
  count = 5
State 5: <reset()>
  count = 0
```

The last step is the one that broke the rule. This rule is checked on every step as the search goes, so the trace is a shortest one. In an async model a step is one stretch of a task between `await`s, so a stale write landing after an `await` breaks the rule too.

## Limit the search with a constraint

`@tla.constraint` doesn't check anything. It tells tla-py where to stop searching. This counter has no upper bound:

```python
import tla_py as tla

count = 0


def increment() -> None:
    global count
    count += 1


@tla.constraint
def small() -> bool:
    return count < 3


def not_negative() -> bool:
    return count >= 0
```

The run passes with 3 distinct states, where `count` is 0, 1 or 2. As in TLC, the state where the constraint cuts (`count = 3`) is still checked against the rules, but the search doesn't go on from it. A bug that needs `count = 4` is outside the search.

## How tla-py checks these

You don't need this section to use properties.

TLC checks the translation. Each property becomes a TLA+ `PROPERTY` (`<>P`, `[]<>P`, `<>[]P`, `P ~> Q`, and `[][A]_vars` for `@tla.always`). Fairness becomes `WF_vars` or `SF_vars` of each action in `Spec`. Each constraint becomes a `CONSTRAINT`. TLC checks these once, on the whole state graph (`-lncheck final`).

tla-py's own Python search builds the same state graph. For each property it looks for a fair loop that breaks it:

1. It keeps the states a counterexample may stay in. For `eventually P`, those are the states where `P` doesn't hold, reached from the start through such states.
2. It splits them into strongly connected components. One loop through all of a component is the fairest loop inside it. A weakly fair action is honoured if some edge of the component takes it or some state disables it. A strongly fair one is honoured if some edge takes it or no state enables it. A weakly fair action enabled everywhere and taken nowhere rules the component out. A strongly fair action enabled somewhere and taken nowhere is handled by dropping the states that enable it and splitting the rest again (Emerson and Lei's fair-cycle algorithm).
3. It takes the first fair component in the order TLC's depth-first search finds one, enters it by a shortest path, and loops through it visiting what fairness needs, or stutters when nothing is needed.

The two searches may report different loops, depending on the order each walks the graph, so the double-check doesn't require them to match. Instead it replays TLC's loop on the real Python, and checks that each search's loop really is a fair counterexample to the property it names.

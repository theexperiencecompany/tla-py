# Properties

An invariant says a bad state is never reached. Decorators state rules about steps and about the future, the ones TLA+ and [TLA-ts](https://github.com/aidenybai/tla-ts) check. This page runs one model for each.

| Decorator | Meaning |
| --- | --- |
| `@tla.always` | The function returns `True` for every step. It takes the state before the step |
| `@tla.eventually` | The function returns `True` at some point |
| `@tla.always_eventually` | The function returns `True` again and again, forever |
| `@tla.eventually_always` | From some point on, the function returns `True` forever |
| `@tla.leads_to(other)` | After the function returns `True`, `other` returns `True` too |
| `@tla.fair`, `@tla.strong_fair` | tla-py ignores runs that could call the action forever but never do |
| `@tla.constraint` | tla-py doesn't search past states where the function doesn't return `True` |

Properties and constraints are functions without parameters that read state and return a bool (`@tla.always` takes one parameter). They are not invariants, checks or actions. An interpreter error inside one fails the check, as it does in an invariant.

## A liveness property fails when the model can stall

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
Error: Temporal property finishes was violated.
Error: The following behavior constitutes a counter-example:
State 1: <Initial predicate>
  status = 'queued'
State 2: <start()>
  status = 'running'
State 3: Stuttering
```

`Stuttering` means the state stays the same forever. Nothing in the file says that `finish` is ever called, so a job that starts and never finishes is a legal run of this model.

## Fairness rules out the stalled runs

Fairness is the requirement that an action that can run does run. Mark both actions `@tla.fair` and the run passes with 3 distinct states. Mark only `finish` and it fails with `State 2: Stuttering` after the initial state, because `start` may never be called.

Mark an action fair only where the real system gives that guarantee. A scheduler that retries gives it. A user who may never click doesn't.

Fairness holds per argument list: `@tla.fair` on `send(to: Literal["a", "b"])` makes `send("a")` and `send("b")` each fair. Each fair argument list is one fairness condition for TLC, and its liveness check slows down quickly as conditions add up, most of all strongly fair ones: 18 strongly fair conditions (three actions with six argument lists each) took TLC 236 s on a 495-state model. Narrow parameter types to the values that matter, and prefer `@tla.fair` where it is enough. On an `async def` it covers starting the call with each argument list and resuming each of its tasks in flight, and, for real application code, answering the I/O its tasks wait on. Logical time passing is never fair.

## Strong fairness for an action that can't always run

`@tla.fair` covers an action that can run from some point on without a break. It doesn't cover one that other steps keep switching off:

```python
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

`Back to state 1` means the run loops: the server flaps forever and `send` is never called. Mark `send` `@tla.strong_fair` and the run passes. Strong fairness requires the call when the action can run again and again, even with breaks.

## Repeating and settling

```python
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

`@tla.leads_to` takes a second function, which can be a private helper. Add this to the job model with both actions fair:

```python
def _is_done() -> bool:
    return status == "done"


@tla.leads_to(_is_done)
def is_running() -> bool:
    return status == "running"
```

The run passes: every state where the job is running is followed by a state where it is done. Without fairness it fails, stuttering in the running state.

## A rule about each step

An `@tla.always` function takes one parameter, the state before the step, and reads the state after the step from the module:

```python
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

The last step is the one that broke the rule. It is checked on every step during the search, so the trace is a shortest one. In an async model a step is one stretch of a task, so a stale write landing after an `await` breaks the rule too.

## Cut the search with a constraint

`@tla.constraint` limits the search instead of checking a rule. This counter has no upper bound:

```python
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

The run passes with 3 distinct states, where `count` is 0, 1 or 2. As in TLC, the state the constraint cuts at (`count = 3`) is still checked against the invariants, but it isn't counted or explored; a bug that needs `count = 4` is outside the search.

## How it is checked

TLC checks the translation: each property is a `PROPERTY` (`<>P`, `[]<>P`, `<>[]P`, `P ~> Q`, and `[][A]_vars` for `@tla.always`), fairness is `WF_vars` or `SF_vars` of each action in `Spec`, and each constraint is a `CONSTRAINT`. TLC checks liveness once, on the whole state graph (`-lncheck final`).

The Python search builds the same state graph and, for each property, looks for a fair loop that breaks it:

1. It keeps the states a counterexample may stay in (for `eventually P`, those where `P` doesn't hold, reached from initial states through such states).
2. It splits them into strongly connected components. One loop through all of a component is the fairest loop inside it: a weakly fair action is honoured if some edge of the component takes it or some state disables it, and a strongly fair one if some edge takes it or no state enables it. A weakly fair action enabled everywhere and taken nowhere rules the component out. A strongly fair action enabled somewhere and taken nowhere is avoided by dropping the states that enable it and splitting the rest again (Emerson and Lei's fair-cycle algorithm).
3. It takes the first fair component in the order TLC's depth-first search finds one, enters it at its root by a shortest path, and loops through it visiting what fairness needs, or stutters when nothing is needed.

Which lasso a search reports depends on the order it walks the graph, so the cross-check doesn't require the two lassos to be equal. It replays TLC's lasso on the real Python, and checks that each engine's lasso is a real, fair counterexample to the property it names in the Python state graph.

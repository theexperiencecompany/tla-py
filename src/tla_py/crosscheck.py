"""Compare the TLC verdict on the TLA+ translation with running the Python directly."""

from tla_py.display import show
from tla_py.liveness import lasso_differences
from tla_py.model import Model, State
from tla_py.tasks import key_of
from tla_py.verdict import Outcome, Result

# Violations of a safety rule: both searches are breadth-first, so both report a shortest trace.
SAFETY_VIOLATIONS = (Outcome.INVARIANT, Outcome.STEP_RULE, Outcome.EXCEPTION, Outcome.DEADLOCK)


def find_differences(model: Model, direct: Result, tlc: Result) -> list[str]:
    """Return how the two verdicts differ; empty when they agree.

    When both pass, they must have reached the same states, value for value: the same number of states
    can hold different values, and then a rule may hold in the translation and break in the Python.

    Both searches are breadth-first, so a model with several bugs at the same depth may
    have each engine report a different one. That counts as agreement: TLC's counterexample
    is replayed and confirmed on the real Python before it becomes a Result.

    A liveness counterexample is a lasso, and which one a search reports depends on the order
    it walks the graph, so the two lassos are not compared with each other. Instead each one,
    TLC's replayed on the real Python, must be a fair counterexample to the property it names in
    the Python search's state graph: every step a real step, the loop fair to every fair action,
    and the property false along it.
    """
    if direct.outcome in SAFETY_VIOLATIONS and tlc.outcome in SAFETY_VIOLATIONS:
        if len(direct.trace) != len(tlc.trace):
            return [f"shortest trace: Python {len(direct.trace)} steps, TLC {len(tlc.trace)} steps"]
        return []
    if direct.outcome is not tlc.outcome:
        return [f"outcome: Python {direct.outcome}, TLC {tlc.outcome}"]
    if direct.outcome is Outcome.PASSED and direct.distinct != tlc.distinct:
        return [f"distinct states: Python {direct.distinct}, TLC {tlc.distinct}"]
    if direct.outcome is Outcome.PASSED and direct.states is not None and tlc.states is not None:
        return _state_differences(model, direct, tlc)
    if direct.outcome is Outcome.TEMPORAL:
        differences = []
        for engine, result in (("Python", direct), ("TLC", tlc)):
            if result.lasso is None:
                differences.append(f"{engine} reported a liveness violation without a lasso")
                continue
            problem = lasso_differences(direct.graph, result.property_name, result.lasso)
            if problem:
                differences.append(f"{engine}'s counterexample to {result.property_name}: {problem}")
        return differences
    return []


def _state_differences(model: Model, direct: Result, tlc: Result) -> list[str]:
    """Name a state only one engine reached; TLC's are all compared unless it reached more than were read."""
    python = {key_of(state, model): state for state in direct.states or ()}
    found = set()
    count = 0
    for state in tlc.states or ():
        count += 1
        key = key_of(state, model)
        if key not in python:
            return [f"TLC reached a state the Python never does: {_shown(model, state)}"]
        found.add(key)
    if count == tlc.distinct and (missed := python.keys() - found):
        return [f"the Python reaches a state TLC never does: {_shown(model, python[missed.pop()])}"]
    return []


def _shown(model: Model, state: State) -> str:
    return ", ".join(f"{name} = {show(state[name])}" for name in model.shown_names)

"""Compare the TLC verdict on the TLA+ translation with running the Python directly."""

from tla_py.liveness import lasso_differences
from tla_py.verdict import Outcome, Result

# Violations of a safety rule: both searches are breadth-first, so both report a shortest trace.
SAFETY_VIOLATIONS = (Outcome.INVARIANT, Outcome.STEP_RULE, Outcome.EXCEPTION, Outcome.DEADLOCK)


def find_differences(direct: Result, tlc: Result) -> list[str]:
    """Return how the two verdicts differ; empty when they agree.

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

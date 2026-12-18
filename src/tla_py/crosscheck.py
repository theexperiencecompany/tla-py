"""Compare the TLC verdict on the TLA+ translation with running the Python directly."""

from tla_py.checker import Outcome, Result


def find_differences(direct: Result, tlc: Result) -> list[str]:
    """Return how the two verdicts differ; empty when they agree.

    Both searches are breadth-first, so a model with several bugs at the same depth may
    have each engine report a different one. That counts as agreement: TLC's counterexample
    is replayed and confirmed on the real Python before it becomes a Result.
    """
    violations = (Outcome.INVARIANT, Outcome.EXCEPTION, Outcome.DEADLOCK)
    if direct.outcome in violations and tlc.outcome in violations:
        if len(direct.trace) != len(tlc.trace):
            return [f"shortest trace: Python {len(direct.trace)} steps, TLC {len(tlc.trace)} steps"]
        return []
    if direct.outcome is not tlc.outcome:
        return [f"outcome: Python {direct.outcome}, TLC {tlc.outcome}"]
    if direct.outcome is Outcome.PASSED and direct.distinct != tlc.distinct:
        return [f"distinct states: Python {direct.distinct}, TLC {tlc.distinct}"]
    return []

"""Compare the TLC verdict on the TLA+ translation with running the Python directly."""

import re

from tla_py.checker import Outcome, Result

EXCEPTION_CLASS = re.compile(r"^(?:Check (\S+) raised )?([A-Za-z_]\w*)")


class CrossCheckError(Exception):
    """TLC on the translation and the Python itself disagree: a tla-py bug."""


def find_differences(direct: Result, tlc: Result) -> list[str]:
    """Return how the two verdicts differ; empty when they agree."""
    if direct.outcome is not tlc.outcome:
        return [f"outcome: Python {direct.outcome}, TLC {tlc.outcome}"]
    differences = []
    if direct.outcome is Outcome.INVARIANT and direct.message != tlc.message:
        differences.append(f"invariant: Python {direct.message!r}, TLC {tlc.message!r}")
    if direct.outcome is Outcome.EXCEPTION:
        python_error = EXCEPTION_CLASS.match(direct.message)
        tlc_error = EXCEPTION_CLASS.match(tlc.message)
        if python_error is None or tlc_error is None or python_error.groups() != tlc_error.groups():
            differences.append(f"exception: Python {direct.message!r}, TLC {tlc.message!r}")
    is_violation = direct.outcome not in (Outcome.PASSED, Outcome.BOUND)
    if is_violation and len(direct.trace) != len(tlc.trace):
        differences.append(f"shortest trace: Python {len(direct.trace)} steps, TLC {len(tlc.trace)} steps")
    if direct.outcome is Outcome.PASSED and direct.distinct != tlc.distinct:
        differences.append(f"distinct states: Python {direct.distinct}, TLC {tlc.distinct}")
    return differences

"""The regular-expression cases alone, for a quick run."""

from tests.conformance_cases import CASES

CASES = [case for case in CASES if "re." in case]

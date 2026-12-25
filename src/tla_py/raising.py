"""Tell an error the code raises on purpose from one Python raises because the code went wrong."""

import ast
import dis
import functools
import types
from pathlib import Path

RAISE = dis.opmap["RAISE_VARARGS"]


class NotAStepError(Exception):
    """Raised in place of an error that says nothing of the code: the call is no step, as a refused one is none."""


@functools.lru_cache(maxsize=2_000)
def raise_lines(path: str) -> frozenset[int]:
    """The lines a raise statement covers in a source file; none for a file that can't be read."""
    try:
        tree = ast.parse(Path(path).read_text(encoding="utf-8"), filename=path)
    except (OSError, SyntaxError, ValueError):
        return frozenset()
    raises = [node for node in ast.walk(tree) if isinstance(node, ast.Raise)]
    return frozenset(line for node in raises for line in range(node.lineno, (node.end_lineno or node.lineno) + 1))


def is_raised_by_statement(error: BaseException) -> bool:
    """True when a raise statement, in any file, made the error, or sys.exit() did.

    By the instruction that ran: in raise ValueError(1 / 0) the division fails on the statement's own line.
    """
    if isinstance(error, SystemExit):
        return True
    trace = _innermost(error)
    if trace is None or trace.tb_frame.f_code.co_code[trace.tb_lasti] != RAISE:
        return False
    # A failed assert runs the same instruction.
    return trace.tb_lineno in raise_lines(trace.tb_frame.f_code.co_filename)


def place_of(error: BaseException) -> tuple[str, int]:
    """The file and line an error was raised at."""
    trace = _innermost(error)
    return ("", 0) if trace is None else (trace.tb_frame.f_code.co_filename, trace.tb_lineno)


def _innermost(error: BaseException) -> types.TracebackType | None:
    trace = error.__traceback__
    while trace is not None and trace.tb_next is not None:
        trace = trace.tb_next
    return trace

"""Application code with a module-level counter tla-py can't see: every call hands out the next number."""

import itertools

_ids = itertools.count(1)


def next_id() -> int:
    return next(_ids)

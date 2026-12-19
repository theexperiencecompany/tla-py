"""The job starts done and can be reopened forever: eventually done already holds in the first state."""

from typing import Literal

import tla_py as tla

status: Literal["queued", "done"] = "done"


def reopen() -> None:
    global status
    if status != "done":
        return
    status = "queued"


@tla.eventually
def finishes() -> bool:
    return status == "done"

"""A job starts, then finishes, but nothing makes anyone call either: the run can stall."""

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

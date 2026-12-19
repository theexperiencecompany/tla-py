"""Only finish is fair, so the job may never start: the run stutters in the initial state."""

from typing import Literal

import tla_py as tla

status: Literal["queued", "running", "done"] = "queued"


def start() -> None:
    global status
    if status != "queued":
        return
    status = "running"


@tla.fair
def finish() -> None:
    global status
    if status != "running":
        return
    status = "done"


@tla.eventually
def finishes() -> bool:
    return status == "done"

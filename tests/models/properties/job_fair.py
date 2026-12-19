"""Both actions are fair, so the job finishes (TLA-ts: fairness rules out the stalled runs)."""

from typing import Literal

import tla_py as tla

status: Literal["queued", "running", "done"] = "queued"


@tla.fair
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


def _is_done() -> bool:
    return status == "done"


@tla.leads_to(_is_done)
def is_running() -> bool:
    return status == "running"

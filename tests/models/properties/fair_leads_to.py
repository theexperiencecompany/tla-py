"""respond is fair, so every request gets its response."""

import tla_py as tla

requested = False
responded = False


def request() -> None:
    global requested
    if requested:
        return
    requested = True


@tla.fair
def respond() -> None:
    global responded
    if not requested or responded:
        return
    responded = True


def _has_response() -> bool:
    return responded


@tla.leads_to(_has_response)
def has_request() -> bool:
    return requested

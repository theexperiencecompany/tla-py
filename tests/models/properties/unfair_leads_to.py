"""A request leads to a response only if respond is fair: unfair, the model may stall with a request pending."""

import tla_py as tla

requested = False
responded = False


def request() -> None:
    global requested
    if requested:
        return
    requested = True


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

"""The server flaps forever, so a weakly fair send never has to run (TLA-ts: strong fairness)."""

from typing import Literal

import tla_py as tla

server: Literal["up", "down"] = "up"
is_sent = False


@tla.fair
def flap() -> None:
    global server
    server = "down" if server == "up" else "up"


@tla.fair
def send() -> None:
    global is_sent
    if server == "down" or is_sent:
        return
    is_sent = True


@tla.eventually
def delivers() -> bool:
    return is_sent

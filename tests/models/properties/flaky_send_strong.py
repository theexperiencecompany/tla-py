"""send is strongly fair: enabled again and again, it runs, though the server keeps flapping."""

from typing import Literal

import tla_py as tla

server: Literal["up", "down"] = "up"
is_sent = False


@tla.fair
def flap() -> None:
    global server
    server = "down" if server == "up" else "up"


@tla.strong_fair
def send() -> None:
    global is_sent
    if server == "down" or is_sent:
        return
    is_sent = True


@tla.eventually
def delivers() -> bool:
    return is_sent

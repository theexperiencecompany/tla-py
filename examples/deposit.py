"""Two clients each read the balance, then write it back plus one."""

from typing import Literal

Client = Literal["alice", "bob"]

balance = 0
seen: dict[str, int | None] = {"alice": None, "bob": None}
done = {"alice": False, "bob": False}


def read(client: Client) -> None:
    if done[client] or seen[client] is not None:
        return
    seen[client] = balance


def write(client: Client) -> None:
    global balance
    value = seen[client]
    if value is None:
        return
    balance = value + 1
    seen[client] = None
    done[client] = True


def counts_every_deposit() -> bool:
    return not (done["alice"] and done["bob"]) or balance == 2

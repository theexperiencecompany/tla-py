"""An interpreter error in a property fails the check, as it does in an invariant."""

import tla_py as tla

items: list[int] = []


def push() -> None:
    if len(items) < 2:
        items.append(1)


@tla.eventually
def first_is_one() -> bool:
    return items[0] == 1

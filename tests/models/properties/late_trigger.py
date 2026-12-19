"""x climbs to 3. Even at 0 is followed by x == 1, but even at 2 never is: only the later trigger breaks it."""

import tla_py as tla

x = 0


@tla.fair
def advance() -> None:
    global x
    if x < 3:
        x += 1


def _is_one() -> bool:
    return x == 1


@tla.leads_to(_is_one)
def is_even() -> bool:
    return x in (0, 2)

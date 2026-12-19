"""With only always_eventually, the toggling light passes."""

from typing import Literal

import tla_py as tla

light: Literal["red", "green"] = "red"


@tla.fair
def toggle() -> None:
    global light
    light = "green" if light == "red" else "red"


@tla.always_eventually
def turns_green() -> bool:
    return light == "green"

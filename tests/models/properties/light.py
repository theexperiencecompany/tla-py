"""A light toggles forever: green again and again, but it never settles on green (TLA-ts: repeating and settling)."""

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


@tla.eventually_always
def stays_green() -> bool:
    return light == "green"

from typing import Literal

lock: bool
holder: Literal["a", "b"] | None


def single_holder() -> bool:
    return not lock or holder is not None

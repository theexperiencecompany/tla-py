"""Except clauses naming built-in classes by any spelling, or a library's class, which nothing here raises."""

import asyncio
import json
from typing import Literal

count = 0


def step(key: Literal["x", "y"]) -> None:
    global count
    try:
        count = {"x": 1}[key] + count
        if count > 2:
            raise FileNotFoundError("gone")
    except json.JSONDecodeError:
        count = -1
    except (asyncio.TimeoutError, LookupError):
        count = 3
    except OSError:
        count = 0


def invariant() -> bool:
    return count != -1 and count < 3

import functools
from typing import Literal

from tests.models.decorated.decorators import logged, passthrough, tool

count = 0
__all__ = ["Limit", "bump", "cached_square", "count_is_small", "forwarded", "logged_add", "tool_add"]


class Limit:
    pass


@functools.lru_cache
def cached_square(x: Literal[0, 1]) -> int:
    return x * x


@passthrough
def forwarded(amount: Literal[1, 2]) -> None:
    global count
    if count < 3:
        count += amount


@logged
def logged_add(amount: Literal[1]) -> None:
    global count
    if count < 3:
        count += amount


@tool
def tool_add(amount: Literal[1]) -> None:
    global count
    if count < 3:
        count += amount


def bump(*amounts: Literal[1], **extra: bool) -> None:
    global count
    if count < 3 and not extra.get("a", False):
        count += len(amounts)


def count_is_small() -> bool:
    return count < 3

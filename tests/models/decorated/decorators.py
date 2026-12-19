"""Decorators of every kind tla-py recognises, defined apart from the model so they look like library code."""

import functools
from collections.abc import Callable


def logged(func: Callable[..., object]) -> Callable[..., object]:
    """A wrapper with code of its own: it counts the calls it forwards."""

    @functools.wraps(func)
    def wrapper(*args: object, **kwargs: object) -> object:
        wrapper.calls += 1  # type: ignore[attr-defined]
        return func(*args, **kwargs)

    wrapper.calls = 0  # type: ignore[attr-defined]
    return wrapper


def passthrough(func: Callable[..., object]) -> Callable[..., object]:
    @functools.wraps(func)
    def wrapper(*args: object, **kwargs: object) -> object:
        return func(*args, **kwargs)

    return wrapper


class Tool:
    """Holds a function the way an agent framework's tool object does: called through invoke, not directly."""

    def __init__(self, func: Callable[..., object]) -> None:
        self.func = func
        self.name = func.__name__

    def invoke(self, payload: dict[str, object]) -> object:
        return self.func(**payload)


def tool(func: Callable[..., object]) -> Tool:
    return Tool(func)

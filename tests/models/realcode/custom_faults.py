"""A repository whose calls fail with the application's own error, which the caller handles."""

from typing import Literal

import tla_py as tla


class RepositoryUnavailable(Exception):
    pass


class Repository:
    def __init__(self) -> None:
        self.rows: dict[str, int] = {}

    async def save(self, key: str, value: int) -> None:
        self.rows[key] = value


repository = Repository()
tla.environment(repository, faults=[RepositoryUnavailable])
handled = 0


@tla.max_calls(1)
async def save(value: Literal[1]) -> None:
    global handled
    try:
        await repository.save("a", value)
    except RepositoryUnavailable:
        handled += 1


def no_failure_handled() -> bool:
    return handled == 0

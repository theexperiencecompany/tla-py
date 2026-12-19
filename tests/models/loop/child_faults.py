"""Two tasks gathered by one request each write to a declared stand-in; a failure in one loses its row."""

import asyncio

import tla_py as tla


class Store:
    def __init__(self) -> None:
        self.rows: list[str] = []

    async def write(self, row: str) -> None:
        self.rows.append(row)


store = Store()
tla.environment(store, faults=[ConnectionError])
failed = False
finished = False


@tla.max_calls(1)
async def save_both() -> None:
    global failed, finished
    try:
        await asyncio.gather(store.write("a"), store.write("b"))
    except ConnectionError:
        failed = True
    finished = True


def a_failure_loses_no_row() -> bool:
    """Broken on purpose: an injected failure in one gathered task loses its row."""
    return not failed or len(store.rows) == 2

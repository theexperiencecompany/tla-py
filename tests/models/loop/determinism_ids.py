"""A request stamps a record with ids, random numbers and the time, on either side of an await."""

import asyncio
import datetime
import os
import random
import secrets
import time
import uuid
from datetime import datetime as imported_datetime

import tla_py as tla

records: list[tuple[object, ...]] = []


def _stamp() -> tuple[object, ...]:
    return (
        str(uuid.uuid4()),
        str(uuid.uuid1()),
        random.random(),
        random.Random().randint(0, 10**9),
        secrets.token_hex(4),
        os.urandom(2).hex(),
        time.time(),
        time.monotonic(),
        datetime.datetime.now(datetime.UTC).isoformat(),
        imported_datetime.now().year,
    )


@tla.max_calls(2)
async def stamp() -> None:
    first = _stamp()
    await asyncio.sleep(0)
    records.append((first, _stamp()))


def stamps_differ() -> bool:
    return all(first != second for first, second in records)

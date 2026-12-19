"""Generate random async models that do I/O through a declared stand-in, each with a hand-desugared twin.

The twin spells out what tla-py's environment does: an awaited I/O call is a sleep (the request is in
flight), the stand-in's change plus a possible injected failure, then a second sleep (the reply is on
its way). Which call fails is picked up front as an extra action argument, against a fault budget the
twin keeps itself. The twin uses only translatable Python, so TLC checks it too, and both twins must
reach the same verdict with a shortest trace of the same length.
"""

import random

ENV_STATEMENTS = [
    "n = (n + await STORE_GET(k)) % 4",
    "await STORE_PUT(k, v)",
    "await STORE_PUT(k, (n + 1) % 3)",
    "got = await STORE_GET(k)\nif got == 2:\n    flag = not flag",
    "n = await STORE_INCR(k)",
    "try:\n    await STORE_PUT(k, v)\nexcept ConnectionError:\n    flag = True",
    "try:\n    n = await STORE_GET(k)\nexcept (ConnectionError, TimeoutError):\n    n = 3",
    "try:\n    await STORE_INCR(k)\nexcept TimeoutError:\n    await STORE_PUT(k, 0)",
    "claimed = await STORE_INCR('c')\ntry:\n    await STORE_PUT(k, v)\n"
    "except (ConnectionError, TimeoutError) as error:\n    await STORE_PUT('c', 0)\n    raise error\n"
    "await STORE_PUT('c', 0)",
    "before = n\nawait asyncio.sleep(0)\nn = (before + 1) % 4",
    "if n < 2:\n    STORE_NOTE(k)\n    n += 1",
    "async with lock:\n    got = await STORE_GET(k)\n    await STORE_PUT(k, (got + 1) % 3)",
    "if flag:\n    return",
]

INVARIANTS = [
    "DATA.get('a', 0) != 2",
    "not (flag and n == 2)",
    "DATA.get('c', 0) == 0 or in_flight > 0",
    "n != 3",
    "DATA.get('b', 0) <= DATA.get('a', 0) + 1",
    "DATA.get('log', 0) < 2",
]

ENV_HEADER = """import asyncio
from typing import Literal

import tla_py as tla

Key = Literal["a", "b"]


class Store:
    def __init__(self) -> None:
        self.data: dict[str, int] = {INITIAL}

    async def get(self, k: str) -> int:
        return self.data.get(k, 0)

    async def put(self, k: str, v: int) -> None:
        self.data[k] = v % 3

    async def incr(self, k: str) -> int:
        self.data[k] = (self.data.get(k, 0) + 1) % 3
        return self.data[k]

    def note(self, k: str) -> None:
        self.data["log"] = (self.data.get("log", 0) + 1) % 3


store = Store()
tla.environment(store)
"""

TWIN_HEADER = """import asyncio
from typing import Literal

Key = Literal["a", "b"]
data: dict[str, int] = {INITIAL}
faults_left = 1


def _fault(fail: int, call: int, after: bool) -> bool:
    global faults_left
    if faults_left > 0 and fail == 2 * call - (0 if after else 1):
        faults_left -= 1
        return True
    return False


async def _get(k: str, fail: int, call: int) -> int:
    await asyncio.sleep(0)
    failed = _fault(fail, call, False)
    if failed:
        await asyncio.sleep(0)
        raise ConnectionError("injected")
    got = data.get(k, 0)
    failed = _fault(fail, call, True)
    if failed:
        await asyncio.sleep(0)
        raise TimeoutError("injected")
    await asyncio.sleep(0)
    return got


async def _put(k: str, v: int, fail: int, call: int) -> None:
    await asyncio.sleep(0)
    failed = _fault(fail, call, False)
    if failed:
        await asyncio.sleep(0)
        raise ConnectionError("injected")
    data[k] = v % 3
    failed = _fault(fail, call, True)
    if failed:
        await asyncio.sleep(0)
        raise TimeoutError("injected")
    await asyncio.sleep(0)


async def _incr(k: str, fail: int, call: int) -> int:
    await asyncio.sleep(0)
    failed = _fault(fail, call, False)
    if failed:
        await asyncio.sleep(0)
        raise ConnectionError("injected")
    data[k] = (data.get(k, 0) + 1) % 3
    got = data[k]
    failed = _fault(fail, call, True)
    if failed:
        await asyncio.sleep(0)
        raise TimeoutError("injected")
    await asyncio.sleep(0)
    return got


def _note(k: str, fail: int, call: int) -> None:
    failed = _fault(fail, call, False)
    if failed:
        raise ConnectionError("injected")
    data["log"] = (data.get("log", 0) + 1) % 3
    failed = _fault(fail, call, True)
    if failed:
        raise TimeoutError("injected")
"""

CALLS = {"STORE_GET": "get", "STORE_PUT": "put", "STORE_INCR": "incr", "STORE_NOTE": "note"}


def _closing(line: str, opening: int) -> int:
    depth = 0
    for index in range(opening, len(line)):
        depth += {"(": 1, ")": -1}.get(line[index], 0)
        if depth == 0:
            return index
    raise ValueError(f"unbalanced parentheses in {line!r}")


def _number_calls(body: list[str], *, is_twin: bool) -> tuple[list[str], int]:
    """Give every I/O call its index in the action, as the twin's fault argument counts them."""
    count = 0
    out = []
    for line in body:
        for placeholder, method in CALLS.items():
            while placeholder + "(" in line:
                count += 1
                start = line.index(placeholder + "(")
                close = _closing(line, start + len(placeholder))
                arguments = line[start + len(placeholder) + 1 : close]
                call = f"_{method}({arguments}, fail, {count})" if is_twin else f"store.{method}({arguments})"
                line = line[:start] + call + line[close + 1 :]
        out.append(line)
    return out, count


def generate_env(seed: int) -> tuple[str, str]:
    """Return the source of one model that declares a stand-in, and of its desugared twin."""
    rng = random.Random(seed)
    initial = rng.choice(["{}", '{"a": 1}', '{"a": 2, "c": 1}'])
    limit = rng.choice([1, 1, 2])
    use_max_calls = rng.random() < 0.5
    invariant = rng.choice(INVARIANTS)
    actions = []
    for index in range(rng.choice([1, 1, 2])):
        statements = rng.sample(ENV_STATEMENTS, rng.randint(1, 2))
        body = [line for statement in statements for line in statement.split("\n")]
        actions.append((index, body))
    has_poke = rng.random() < 0.3
    sources = []
    for is_twin in (False, True):
        header = (TWIN_HEADER if is_twin else ENV_HEADER).replace("{INITIAL}", initial)
        lines = [header, "lock = asyncio.Lock()", "n = 0", "flag = False", "in_flight = 0"]
        lines += [f"started{index} = 0" for index, _ in actions]
        for index, body in actions:
            numbered, count = _number_calls(body, is_twin=is_twin)
            parameters = "k: Key, v: Literal[1]"
            if is_twin:
                parameters += f", fail: Literal[{', '.join(str(value) for value in range(2 * count + 1))}]"
            if use_max_calls and not is_twin:
                lines += ["", "", f"@tla.max_calls({limit})"]
            else:
                lines += ["", ""]
            lines += [
                f"async def act{index}({parameters}) -> None:",
                f"    global n, flag, in_flight, started{index}",
            ]
            if not (use_max_calls and not is_twin):
                lines += [f"    if started{index} >= {limit}:", "        return", f"    started{index} += 1"]
            lines += ["    in_flight += 1", "    try:"]
            lines += ["        " + line for line in numbered]
            lines += ["    finally:", "        in_flight -= 1"]
        if has_poke:
            body, count = _number_calls(["STORE_NOTE(k)"], is_twin=is_twin)
            parameters = "k: Key" + (f", fail: Literal[{', '.join(map(str, range(2 * count + 1)))}]" if is_twin else "")
            lines += ["", "", f"def poke({parameters}) -> None:", "    global n", "    if n != 1:", "        return"]
            lines += ["    n = 2"]
            if is_twin:
                lines += [
                    "    try:",
                    "        " + body[0],
                    "    except (ConnectionError, TimeoutError):",
                    "        pass",
                ]
            else:
                lines += ["    " + body[0]]
        data = "data" if is_twin else "store.data"
        lines += ["", "", "def invariant() -> bool:", f"    return {invariant.replace('DATA', data)}", ""]
        sources.append("\n".join(lines))
    return sources[0], sources[1]

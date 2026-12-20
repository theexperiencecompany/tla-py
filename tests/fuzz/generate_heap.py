"""Random models that share lists, dicts and sets between names, containers and calls, and change them in place.

With is_async, the actions are async and await between statements and inside loops over shared
lists, so another task changes a container while one holds it across an await.

Every statement either makes two holders of one container (an alias, a container inside another, a
call that returns its argument, a lambda over one, [[]] * n) or changes a container in place through
one holder, so the heap translation is fuzzed against Python's own sharing. Guards cap every list at three items.
"""

import random

HEAP_STATEMENTS = [
    "if len(view) < 3:\n    view.append(v)",
    "if view:\n    view.pop()",
    "row = grid[v % 2]\nif len(row) < 3:\n    row.append(n)",
    "for row in grid:\n    if len(row) < 3:\n        row.append(v)\n        break",
    "_push(items, v)",
    "_push(grid[1], n)",
    "view = items",
    "view = list(items)",
    "view = items[:]",
    "grid[0] = items",
    "grid[1] = grid[0]",
    "grid = [view, grid[0]]",
    "pair = (items, view)\nif len(pair[1]) < 3:\n    pair[1].append(v)",
    "bucket = table.setdefault(k, [])\nif len(bucket) < 2:\n    bucket.append(v)",
    "if k in table and len(table[k]) < 2:\n    table[k].append(v)",
    "alias = table\nalias[k] = [v]",
    "table[k] = view",
    "if k in table:\n    del table[k]",
    "tags = seen\ntags.add(k)",
    "seen.discard(k)",
    "if len(view) < 3:\n    view += [v]",
    "view = view + [v] if len(view) < 3 else view",
    "if items is view:\n    n = (n + 1) % 3",
    "n = len(_extended(items, v)) % 3",
    "if len(items) < 3:\n    other = _same(items)\n    other.append(v)",
    "items.clear()",
    "if view:\n    view.remove(view[0])",
    "items.sort()",
    "nested = [items]\nif len(nested[0]) < 3:\n    nested[0].append(v)",
    "copy = dict(table)\ncopy[k] = [n]",
    "for key, bucket in table.items():\n    if len(bucket) < 2:\n        bucket.append(v)\n        break",
    "if grid[0] is grid[1]:\n    flag = not flag",
    "flag = items == view",
    "if len(grid[0]) < 3:\n    grid[0] += [v]",
    "items = [x for x in view if x != v]",
    "if len(items) < 3:\n    items.insert(0, n)",
    "view = grid[0] = [v]",
    "top = inner = []\ninner.append(v)\ngrid[v % 2] = top",
    "first = second = table.setdefault(k, [])\nif len(first) < 2:\n    second.append(v)",
    "grid = [[]] * 2\nif len(grid[v]) < 3:\n    grid[v].append(n)",
    "push = lambda value: _push(view, value)\npush(v)",
    "pick = lambda key: table.get(key, items)\nfound = pick(k)\nif len(found) < 3:\n    found.append(n)",
    "pt = pt._replace(x=v)",
    "pt = Point(n, v)\nflag = pt.x == pt[1]",
    "a0, b0 = pt\nn = (a0 + b0) % 3",
    "if tally[k] < 2:\n    tally[k] = tally[k] + 1",
    "if tally[k] < 2:\n    tally[k] += 1",
]

ASYNC_HEAP_STATEMENTS = [
    "mine = items\nawait asyncio.sleep(0)\nif len(mine) < 3:\n    mine.append(v)",
    "await _apush(items, v)",
    "await _apush(grid[v % 2], n)",
    "for row in grid:\n    await asyncio.sleep(0)\n    if len(row) < 3:\n        row.append(v)\n        break",
    "for x in items:\n    await asyncio.sleep(0)\n    n = (n + x) % 3",
    "got = await _aid(view)\nif len(got) < 3:\n    got.append(v)",
    "for key in table:\n    await asyncio.sleep(0)\n    flag = key == k",
    "size = len(view) + await _alen(items)\nn = size % 3",
]

HEAP_INVARIANTS = [
    "len(items) <= 2",
    "len(view) < 3",
    "not (items is view and len(items) == 2)",
    "all(len(row) < 3 for row in grid)",
    "len(table.get('a', [])) < 2",
    "len(seen) < 2",
    "sum(items) < 3",
    "grid[0] != grid[1] or n != 1",
    "not flag",
    "items != view or not items",
]


def generate_heap(seed: int, *, is_async: bool = False) -> str:
    """Return the source of one random model whose containers are shared and changed in place."""
    rng = random.Random(seed)
    lines = [
        *(["import asyncio"] if is_async else []),
        "from collections import namedtuple",
        "from typing import Literal",
        "",
        "Key = Literal['a', 'b']",
        "",
        "n = 0",
        "flag = False",
        f"items = {rng.choice(['[]', '[1]'])}",
        f"view = {rng.choice(['items', '[]', 'list(items)'])}",
        f"grid = {rng.choice(['[[0], [1]]', '[items, [1]]', '[view, view]'])}",
        f"table = {rng.choice(['{}', '{"a": items}', '{"a": [0], "b": view}'])}",
        "seen = set()",
        'Point = namedtuple("Point", "x y")',
        "pt = Point(0, 0)",
        "",
        "",
        "class Tally(dict):",
        "    def __missing__(self, key: str) -> int:",
        "        return 0",
        "",
        "",
        "tally = Tally()",
        "",
        "",
        "def _push(target: list[int], value: int) -> None:",
        "    if len(target) < 3:",
        "        target.append(value)",
        "",
        "",
        "def _same(target: list[int]) -> list[int]:",
        "    return target",
        "",
        "",
        "def _extended(target: list[int], value: int) -> list[int]:",
        "    copy = list(target)",
        "    copy.append(value)",
        "    return copy",
        "",
    ]
    if is_async:
        lines += [
            "",
            "async def _apush(target: list[int], value: int) -> None:",
            "    await asyncio.sleep(0)",
            "    if len(target) < 3:",
            "        target.append(value)",
            "",
            "",
            "async def _aid(target: list[int]) -> list[int]:",
            "    await asyncio.sleep(0)",
            "    return target",
            "",
            "",
            "async def _alen(target: list[int]) -> int:",
            "    await asyncio.sleep(0)",
            "    return len(target)",
            "",
        ]
    statements = HEAP_STATEMENTS + ASYNC_HEAP_STATEMENTS if is_async else HEAP_STATEMENTS
    for index in range(rng.randint(1, 3)):
        lines += [
            "",
            f"{'async ' if is_async else ''}def act{index}(k: Key, v: Literal[0, 1]) -> None:",
            "    global n, flag, items, view, grid, table, seen, pt, tally",
        ]
        for statement in rng.sample(statements, rng.randint(1, 4)):
            if is_async and rng.random() < 0.4:
                lines.append("    await asyncio.sleep(0)")
            lines += ["    " + line for line in statement.split("\n")]
        lines.append("")
    lines += ["", "def invariant() -> bool:", f"    return {rng.choice(HEAP_INVARIANTS)}", ""]
    return "\n".join(lines)

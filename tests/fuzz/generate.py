"""Generate random finite-state models from the translatable subset of Python.

Each program has bounded state (guards cap counters and list lengths), so both
engines finish. The point is breadth: every statement kind, error path and
builtin the translator claims to support shows up across a few hundred seeds.
"""

import random

BASE_STATEMENTS = [
    "if n < 3:\n    n += v",
    "n = (n + v) % 4",
    "n = n // v",
    "n = n % v if v else n",
    "if len(items) < 3:\n    items.append(v)",
    "if items:\n    items.pop()",
    "if items:\n    items.pop(0)",
    "if len(items) < 3:\n    items.insert(0, v)",
    "if v in items:\n    items.remove(v)",
    "items[v] = n % 3",
    "n = items[v]",
    "n = items[-1] if items else n",
    "table[k] = v",
    "n = table[k]",
    "n = table.get(k, 0)",
    "if k in table:\n    del table[k]",
    "table.setdefault(k, v)",
    "n = table.pop(k, n)",
    "seen.add(k)",
    "seen.discard(k)",
    "if k in seen:\n    n = (n + 1) % 4",
    "for item in items:\n    n = (n + item) % 4",
    "for key in table:\n    if table[key] == v:\n        n = v\n        break",
    "for key, value in table.items():\n    n = (n + value) % 4",
    "while n > 0 and n % 2 == 0:\n    n = n // 2",
    "while len(items) > 2:\n    items.pop()",
    "try:\n    n = table[k]\nexcept KeyError:\n    n = 0",
    "try:\n    n = items[v]\nexcept LookupError:\n    n = -1\nelse:\n    n = (n + 1) % 4",
    "try:\n    n = n // v\nfinally:\n    flag = not flag",
    "if n == 2 and v == 0:\n    raise ValueError('rejected')",
    "if v == 2:\n    return",
    "assert n < 4, 'n too big'",
    "n = sum(i for i in items if i > 0) % 4",
    "n = len([i for i in items if i != v])",
    "n = max(items) if items else 0",
    "n = min(n, v)",
    "items = sorted(items)",
    "items = [i % 3 for i in items]",
    "flag = any(i == v for i in items)",
    "flag = all(i < 2 for i in items)",
    "n = next((i for i in items if i > n), n)",
    "table = {key: value % 3 for key, value in table.items()}",
    "n = len(seen) + len(table) - len(items)",
    "n, flag = flag and 1 or 0, not flag",
    "pair = (n, v)\na, b = pair\nn = (a + b) % 4",
    "n = abs(n - v) % 4",
    "n = 3 if flag else n",
    "flag = n in (1, 2) or not items",
    "n = items.index(v) if v in items else n",
    "n = items.count(v)",
    "n = n * v % 4",
    "n = len(list(range(n)))",
    "n = _helper(n, v)",
    "_bump(v)",
]
# Built-in methods and library calls; sync models only, whose header imports what they use.
LIBRARY_STATEMENTS = [
    "text = (text + k)[-3:]",
    "if len(text) < 3:\n    text = text + k.upper()",
    "text = text.replace(k, 'b' if v else '')",
    "text = text.strip(k) or text.lstrip()",
    "n = text.find(k) % 4",
    "n = text.count(k, v) % 4",
    "n = len(text.split(k, v)) % 4",
    "n = len(text.rsplit()) % 4",
    "text = ''.join(sorted(text, reverse=v == 1))",
    "text = f'{n}{k}'",
    "text = text.lower() if v else text.title()",
    "flag = text.startswith(k) or text.endswith(('a', 'B'))",
    "items = [len(part) % 3 for part in text.split('a')][:3]",
    "if text and text[0] == k:\n    text = text[1:]",
    "text = text[::-1]",
    "text = text[v:v + 2]",
    "n = int(text) % 4 if text.isdigit() else n",
    "text = str(n % 4) + text[:2]",
    "n = max(items, key=lambda i: -i) if items else n",
    "n = min(items, default=v)",
    "items = sorted(items, key=lambda i: i % 2, reverse=flag)",
    "items.sort(reverse=v == 2)",
    "items.reverse()",
    "for i, item in enumerate(items):\n    n = (n + i * item) % 4",
    "table = dict(zip(['a', 'b'], items))",
    "flag = isinstance(table.get(k), int)",
    "n = len(f'{n:>3}{k!r}') % 4",
    "text = '{}{}'.format(k, v)",
    "text = text.zfill(v + 1)[:3]",
    "text, _, rest = text.partition(k)",
    "n = n if text < k else (n + 1) % 4",
    "text = text.center(3, k)",
    "n = ord(k) % 4 + text.rfind('b') % 2",
    "n = len(list(zip(items, text))) % 4",
    "text = ''.join(c for c in reversed(text) if c != k)",
    "if (size := len(items)) > 1:\n    n = (n + size) % 4",
    "if len(items) > 1:\n    first, *rest = items\n    items = [*rest, first]",
    "n = round(n / 2 + v / 4) % 4",
    "flag = n / 4 < 0.5 or v * 0.25 == n",
    "text = f'{n / 2:.1f}'[-3:]",
    "n = int(len(text) * 1.5) % 4",
    "n = (n ^ v) | (v & 1)",
    "n = len(json.dumps(table, sort_keys=True)) % 4",
    "items = [len(line) for line in (text + '\\n' + k).splitlines()][:3]",
    "text = re.sub('a+', 'b' if v else '', text)",
    "n = len(re.findall('[ab]', text)) % 4",
    "if m := re.search('(a)(b)?', text + k):\n    text = m.group(1) + (m.group(2) or '')",
    "flag = WORD.fullmatch(text) is not None",
    "n = (datetime(2026, 1, 1 + v) - START).days + (START + timedelta(hours=n)).hour % 2",
    "text = (START + timedelta(days=n)).strftime('%d')[-1:]",
]

STATEMENTS = BASE_STATEMENTS + LIBRARY_STATEMENTS

INVARIANTS = [
    "n < 3",
    "len(items) <= 2",
    "all(i < 2 for i in items)",
    "table.get('a', 0) != 2",
    "not (flag and n == 2)",
    "len(seen) < 2",
    "sum(items) < 4",
    "n != -1",
    "'b' not in table or table['b'] != 1",
    "len(text) < 3",
    "text != 'ab' and 'bb' not in text",
]
CHECKS = ["items[0]", "table['a']", "n // len(items)", "max(items)", "table[n]", "int(text)", "text.index('a')"]


def generate(seed: int) -> str:
    """Return the source of one random model."""
    rng = random.Random(seed)
    lines = [
        "import json",
        "import re",
        "from datetime import datetime, timedelta",
        "from typing import Literal",
        "",
        "WORD = re.compile('[a-z]+')",
        "START = datetime(2026, 1, 1)",
        "",
        "Key = Literal['a', 'b']",
        "",
        f"n = {rng.choice([0, 1])}",
        f"items = {rng.choice(['[]', '[1]', '[0, 2]'])}",
        f"table = {rng.choice(['{}', '{"a": 0}', '{"a": 1, "b": 2}'])}",
        "seen = set()",
        "flag = False",
        f"text = {rng.choice(["''", "'a'", "' b'"])}",
        "",
        "",
        "def _helper(x: int, y: int) -> int:",
        "    return (x + y) % 3",
        "",
        "",
        "def _bump(amount: int) -> None:",
        "    global n",
        "    if n < 3:",
        "        n = (n + amount) % 4",
        "",
    ]
    for index in range(rng.randint(1, 3)):
        lines += [
            "",
            f"def act{index}(k: Key, v: Literal[0, 1, 2]) -> None:",
            "    global n, items, table, seen, flag, text",
        ]
        for statement in rng.sample(STATEMENTS, rng.randint(1, 4)):
            lines += ["    " + line for line in statement.split("\n")]
        lines.append("")
    lines += ["", "def invariant() -> bool:", f"    return {rng.choice(INVARIANTS)}", ""]
    if rng.random() < 0.4:
        lines += ["", "def check() -> int:", f"    return {rng.choice(CHECKS)}", ""]
    return "\n".join(lines)


ASYNC_STATEMENTS = [
    "await asyncio.sleep(0)",
    "before = n\nawait asyncio.sleep(0)\nn = (before + 1) % 4",
    "n = (n + await _get(v)) % 4",
    "n += await _get(v)\nn = n % 4",
    "if n < 2:\n    await asyncio.sleep(0)\n    n += 1",
    "if await _get(v) > 1:\n    flag = not flag",
    "for item in list(items):\n    await asyncio.sleep(0)\n    n = (n + item) % 4",
    "for item in [1, 2]:\n    if item == v:\n        continue\n    await asyncio.sleep(0)\n    if n == 3:\n"
    "        break\nelse:\n    flag = not flag",
    "for item in [1, 2]:\n    try:\n        await asyncio.sleep(0)\n        if item == v:\n            break\n"
    "    finally:\n        n = (n + item) % 4",
    "while n > 0 and n % 2 == 0:\n    await asyncio.sleep(0)\n    n = n // 2",
    "while flag:\n    flag = False\n    await asyncio.sleep(0)",
    "try:\n    await _risky(v)\nexcept ValueError:\n    await asyncio.sleep(0)\n    n = 0\nelse:\n    n = (n + 1) % 4\n"
    "finally:\n    flag = not flag",
    "try:\n    await asyncio.sleep(0)\n    n = table[k]\nexcept KeyError:\n    n = 3",
    "try:\n    await asyncio.sleep(0)\n    if v == 0:\n        raise KeyError('x')\nexcept KeyError as error:\n"
    "    await asyncio.sleep(0)\n    n = 2\n    raise error",
    "try:\n    for item in list(items):\n        await asyncio.sleep(0)\n        if item == v:\n            return\n"
    "finally:\n    n = (n + 1) % 4",
    "async with lock:\n    before = n\n    await asyncio.sleep(0)\n    n = (before + v) % 4",
    "async with lock:\n    if v == 2:\n        raise ValueError('inside')\n    await asyncio.sleep(0)\n    flag = True",
    "async with lock:\n    if v == 1:\n        return\n    if len(items) < 3:\n        items.append(n % 3)",
    "await _bump(v)",
    "if len(items) < 3:\n    got = await _get(v)\n    items.append(got)",
    "table[k] = await _get(v)",
    "pair = (n, await _get(v))\nn = (pair[0] + pair[1]) % 4",
    "n = max(n, await _get(v))",
    "await _locked_bump()",
    "async for item in _count(v):\n    n = (n + item) % 4",
    "async for item in _count(2):\n    await asyncio.sleep(0)\n    if item == v:\n        break\n"
    "else:\n    flag = not flag",
    "try:\n    async for item in _count_risky(v):\n        n = (n + item) % 4\nexcept ValueError:\n    n = 0",
]


def generate_async(seed: int) -> str:
    """Return the source of one random model whose actions are async."""
    rng = random.Random(seed)
    lines = [
        "import asyncio",
        "from typing import Literal",
        "",
        "Key = Literal['a', 'b']",
        "",
        f"n = {rng.choice([0, 1])}",
        f"items = {rng.choice(['[]', '[1]', '[0, 2]'])}",
        f"table = {rng.choice(['{}', '{"a": 0}', '{"a": 1, "b": 2}'])}",
        "seen = set()",
        "flag = False",
        # The shared invariants and checks read text, as the sync models' str statements change it.
        f"text = {rng.choice(["''", "'a'", "' b'"])}",
        "started = 0",
        "lock = asyncio.Lock()",
        "",
        "",
        "async def _get(x: int) -> int:",
        "    await asyncio.sleep(0)",
        "    return (n + x) % 3",
        "",
        "",
        "async def _bump(amount: int) -> None:",
        "    global n",
        "    before = n",
        "    await asyncio.sleep(0)",
        "    n = (before + amount) % 4",
        "",
        "",
        "async def _risky(x: int) -> None:",
        "    await asyncio.sleep(0)",
        "    if x == n % 3:",
        "        raise ValueError('risky')",
        "",
        "",
        "async def _locked_bump() -> None:",
        "    global n",
        "    async with lock:",
        "        await _bump(1)",
        "",
        "",
        "async def _count(limit: int):",
        "    i = 0",
        "    while i < limit:",
        "        await asyncio.sleep(0)",
        "        yield (n + i) % 3",
        "        i += 1",
        "",
        "",
        "async def _count_risky(x: int):",
        "    yield 1",
        "    await _risky(x)",
        "    yield 2",
        "",
    ]
    for index in range(rng.randint(1, 2)):
        lines += [
            "",
            f"async def act{index}(k: Key, v: Literal[0, 1, 2]) -> None:",
            "    global n, items, table, seen, flag, started",
            f"    if started >= {rng.choice([2, 3])}:",
            "        return",
            "    started += 1",
        ]
        statements = rng.sample(ASYNC_STATEMENTS, rng.randint(1, 3))
        statements += rng.sample(BASE_STATEMENTS[:-2], rng.randint(0, 1))
        rng.shuffle(statements)
        for statement in statements:
            lines += ["    " + line for line in statement.split("\n")]
        lines.append("")
    if rng.random() < 0.3:
        lines += ["", "def reset() -> None:", "    global flag", "    if flag:", "        flag = False", ""]
    lines += ["", "def invariant() -> bool:", f"    return {rng.choice(INVARIANTS)}", ""]
    if rng.random() < 0.3:
        lines += ["", "def check() -> int:", f"    return {rng.choice(CHECKS)}", ""]
    return "\n".join(lines)


OBJECT_STATEMENTS = [
    "if box.count < 3:\n    box.add(Item(v))",
    "if box.items:\n    box.items.pop()",
    "first.v = (first.v + v) % 3",
    "box.count = (box.count + 1) % 3",
    "box.count += v\nbox.count = box.count % 3",
    "n = box.total() % 4",
    "n = box.size % 4",
    "other.count = 0",
    "if item.v == v:\n    first = item",
    "item.v = v\nn = (n + item.v) % 4",
    "if len(first.tags) < 2:\n    first.tags.append(v)",
    "if len(box.items) < 2:\n    box.items.append(first)",
    "n = _helper(v, scale=2, extra=n) % 4",
    "n = _helper(scale=1, x=v) % 4",
    "n = _spread(v, 1, 2, w=v) % 4",
    "flag = isinstance(first, Item) and not isinstance(box, Item)",
    "flag = bool(box.items) and box.items[-1] is first",
    "flag = first == Item(v)",
    "flag = box.items == [first]",
    "try:\n    n = box.items[v].v\nexcept IndexError:\n    n = 0",
    "color = Color.RED if v else Color.BLUE",
    "flag = color == Color.RED",
    "n = color.value % 4",
    "if box.bump(v):\n    flag = not flag",
    "n = (n + len(box.items)) % 4",
    "first = Item(n % 2)\nfirst.tags.append(v)",
    "n = (box.count + _helper(first.v)) % 4",
    "try:\n    frozen.k = v\nexcept AttributeError:\n    flag = not flag",
    "if k == 'a':\n    other = box\nelse:\n    other = Box()",
]

OBJECT_INVARIANTS = [
    "box.count < 3",
    "n != 3",
    "all(i.v < 2 for i in box.items)",
    "not (flag and n == 2)",
    "first.v < 2",
    "len(box.items) <= 2",
    "box is other or other.count == 0",
    "color == Color.RED or n != 1",
    "len(first.tags) < 2",
]
OBJECT_CHECKS = [
    "box.items[n - 1].v if n else 0",
    "first.tags[n - 1] if n else 0",
    "frozen.k // (2 - n)",
    "box.total() // (1 - first.v) if box.items else 0",
]


def generate_objects(seed: int) -> str:
    """Return the source of one random model over classes, dataclasses, Enums, keywords and decorators."""
    rng = random.Random(seed)
    lines = [
        "import enum",
        "import functools",
        "from dataclasses import dataclass, field",
        "from typing import Literal",
        "",
        "Key = Literal['a', 'b']",
        "",
        "",
        "class Color(enum.Enum):",
        "    RED = 1",
        "    BLUE = 2",
        "",
        "",
        "@dataclass",
        "class Item:",
        "    v: Literal[0, 1]",
        "    tags: list[int] = field(default_factory=list, init=False)",
        "",
        "",
        "@dataclass(frozen=True)",
        "class Frozen:",
        "    k: int",
        "",
        "",
        "class Box:",
        "    limit = 3",
        "",
        "    def __init__(self) -> None:",
        "        self.items = []",
        "        self.count = 0",
        "",
        "    def add(self, item: Item) -> None:",
        "        if len(self.items) < 2:",
        "            self.items.append(item)",
        "",
        "    def total(self) -> int:",
        "        return sum(i.v for i in self.items)",
        "",
        "    @property",
        "    def size(self) -> int:",
        "        return len(self.items)",
        "",
        "    def bump(self, by: int) -> bool:",
        "        if self.count + by >= self.limit:",
        "            return False",
        "        self.count += by",
        "        return True",
        "",
        "",
        f"box = {rng.choice(['Box()', 'Box()'])}",
        f"other = {rng.choice(['box', 'Box()'])}",
        f"first = Item({rng.choice([0, 1])})",
        "frozen = Frozen(1)",
        f"color = {rng.choice(['Color.RED', 'Color.BLUE'])}",
        "n = 0",
        "flag = False",
        "",
        "",
        "def _helper(x: int, *, scale: int = 1, **extra: int) -> int:",
        "    return (x * scale + sum(extra.values())) % 3",
        "",
        "",
        "def _spread(*values: int, w: int = 0) -> int:",
        "    return (sum(values) + w) % 4",
        "",
        "",
        "def _same(func):",
        "    @functools.wraps(func)",
        "    def wrapper(*args, **kwargs):",
        "        return func(*args, **kwargs)",
        "",
        "    return wrapper",
        "",
    ]
    for index in range(rng.randint(1, 3)):
        decorated = rng.random() < 0.3
        signature = rng.choice(
            [
                "k: Key, v: Literal[0, 1, 2], item: Item",
                "k: Key, *, v: Literal[0, 1] = 0, item: Item = Item(0)",
                "item: Item, v: Literal[0, 1], k: Key = 'a'",
            ]
        )
        lines += [""] + (["@_same"] if decorated else [])
        lines += [f"def act{index}({signature}) -> None:", "    global n, flag, first, color, other"]
        for statement in rng.sample(OBJECT_STATEMENTS, rng.randint(1, 4)):
            lines += ["    " + line for line in statement.split("\n")]
        lines.append("")
    lines += ["", "def invariant() -> bool:", f"    return {rng.choice(OBJECT_INVARIANTS)}", ""]
    if rng.random() < 0.4:
        lines += ["", "def check() -> int:", f"    return {rng.choice(OBJECT_CHECKS)}", ""]
    return "\n".join(lines)

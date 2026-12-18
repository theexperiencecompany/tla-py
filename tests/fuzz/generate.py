"""Generate random finite-state models from the translatable subset of Python.

Each program has bounded state (guards cap counters and list lengths), so both
engines finish. The point is breadth: every statement kind, error path and
builtin the translator claims to support shows up across a few hundred seeds.
"""

import random

STATEMENTS = [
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
]
CHECKS = ["items[0]", "table['a']", "n // len(items)", "max(items)", "table[n]"]


def generate(seed: int) -> str:
    """Return the source of one random model."""
    rng = random.Random(seed)
    lines = [
        "from typing import Literal",
        "",
        "Key = Literal['a', 'b']",
        "",
        f"n = {rng.choice([0, 1])}",
        f"items = {rng.choice(['[]', '[1]', '[0, 2]'])}",
        f"table = {rng.choice(['{}', '{"a": 0}', '{"a": 1, "b": 2}'])}",
        "seen = set()",
        "flag = False",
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
        lines += ["", f"def act{index}(k: Key, v: Literal[0, 1, 2]) -> None:", "    global n, items, table, seen, flag"]
        for statement in rng.sample(STATEMENTS, rng.randint(1, 4)):
            lines += ["    " + line for line in statement.split("\n")]
        lines.append("")
    lines += ["", "def invariant() -> bool:", f"    return {rng.choice(INVARIANTS)}", ""]
    if rng.random() < 0.4:
        lines += ["", "def check() -> int:", f"    return {rng.choice(CHECKS)}", ""]
    return "\n".join(lines)

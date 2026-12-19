"""Add random properties, fairness and constraints to a generated model.

The base model comes from generate or generate_async; this adds an import of tla_py, marks some
actions fair or strongly fair, and appends liveness properties, an always rule and sometimes a
constraint, all over the state every generated model has (n, items, table, seen, flag).
"""

import random

from tests.fuzz.generate import generate, generate_async

PREDICATES = [
    "n == 0",
    "n >= 2",
    "flag",
    "not flag",
    "len(items) == 0",
    "len(items) >= 2",
    "'a' in table",
    "len(seen) == 1",
    "n % 2 == 1",
    "sum(items) > 1",
]
STEP_RULES = [
    "n >= before.n or n == 0",
    "len(items) >= len(before.items) or not items",
    "flag or not before.flag",
    "len(seen) >= len(before.seen)",
    "table == before.table or 'b' in table",
]
CONSTRAINTS = ["len(items) <= 2", "n < 3", "len(table) <= 1", "not (flag and n == 3)"]
KINDS = ["eventually", "always_eventually", "eventually_always", "leads_to"]


def generate_with_properties(seed: int, *, is_async: bool = False) -> str:
    """Return the source of one random model with properties, fairness and constraints."""
    source = (generate_async if is_async else generate)(seed)
    rng = random.Random(seed * 7919 + 17)
    lines = ["import tla_py as tla", *source.split("\n")]
    marked = []
    is_strong_used = False
    for line in lines:
        if line.startswith(("def act", "async def act")) and rng.random() < 0.7:
            # TLC's liveness check grows fast with strongly fair argument lists: one such action at most.
            is_strong = not is_strong_used and rng.random() < 0.3
            is_strong_used = is_strong_used or is_strong
            marked.append("@tla.strong_fair" if is_strong else "@tla.fair")
        marked.append(line)
    lines = marked
    if rng.random() < 0.5:
        # Leave room for the liveness properties: an invariant that fails first hides them.
        position = lines.index("def invariant() -> bool:") + 1
        lines[position] = "    return True"
    for index in range(rng.randint(1, 2)):
        kind = rng.choice(KINDS)
        if kind == "leads_to":
            lines += ["", "", f"def _target{index}() -> bool:", f"    return {rng.choice(PREDICATES)}"]
            lines += ["", "", f"@tla.leads_to(_target{index})"]
        else:
            lines += ["", "", f"@tla.{kind}"]
        lines += [f"def prop{index}() -> bool:", f"    return {rng.choice(PREDICATES)}"]
    if rng.random() < 0.4:
        lines += ["", "", "@tla.always", "def step_rule(before: tla.Before) -> bool:"]
        lines += [f"    return {rng.choice(STEP_RULES)}"]
    if rng.random() < 0.3:
        lines += ["", "", "@tla.constraint", "def bounded() -> bool:", f"    return {rng.choice(CONSTRAINTS)}"]
    return "\n".join(lines) + "\n"

"""Which module state a function writes, when names of its nested functions are the same as a module's."""

from pathlib import Path

import pytest

from tla_py.checker import check
from tla_py.model import Model, load_model
from tla_py.verdict import Outcome

# In each, bump writes nothing but count: every other name of the module's is a nested function's own.
OWN_NAMES = {
    "a parameter": "def add(items):\n        items.append(1)\n    add([])",
    "a parameter with a default": "def add(*n, items=None):\n        items = items or []\n        items.extend(n)\n"
    "    add(1)",
    "a local": "def add():\n        items = []\n        items.append(1)\n    add()",
    "a lambda's parameter": "(lambda items: items.append(1))([])",
    "a parameter two functions down": (
        "def add(items):\n        def one():\n            items.append(1)\n        one()\n    add([])"
    ),
    "a comprehension's name": "found = [items.append(1) for items in [[]]]",
    "a class body's name": "class Held:\n        items = []\n        items.append(1)",
}
# In each, bump changes the module's items, beside a nested function that has its own.
MODULE_NAMES = {
    "beside a local": "def look():\n        items = []\n        return items\n    look()\n    items.append(1)",
    "beside a parameter": "def look(items):\n        return items\n    look([])\n    items.append(1)",
    "beside a comprehension's name": "found = [items for items in [[]]]\n    items.append(1)",
    "in a nested function": "def add():\n        items.append(1)\n    add()",
    "in a nested function that says global": "def add():\n        global items\n        items = [1]\n    add()",
    "through a parameter": "def add(held):\n        held.append(1)\n    add(items)",
    "through a keyword": "def add(*, held):\n        held.append(1)\n    add(held=items)",
    "through a module function's parameter": "_push(items)",
    "through a module function's keyword": "_push(held=items)",
    "through a module function's keyword-only parameter": "_push_by_name(held=items)",
}


def model_of(tmp_path: Path, body: str) -> Model:
    path = tmp_path / "model.py"
    path.write_text(
        "items: list[int] = []\ncount = 0\n\n\ndef _push(held):\n    held.append(1)\n\n\n"
        "def _push_by_name(*, held):\n    held.append(1)\n\n\n"
        f"def bump() -> None:\n    global count\n    {body}\n    count = 1\n\n\n"
        "def nothing_added() -> bool:\n    return not items\n"
    )
    return load_model(path)


@pytest.mark.parametrize("body", OWN_NAMES.values(), ids=OWN_NAMES.keys())
def test_a_nested_function_s_own_name_is_not_the_module_s(body: str, tmp_path: Path):
    assert model_of(tmp_path, body).writes["bump"] == {"count"}


@pytest.mark.parametrize("body", MODULE_NAMES.values(), ids=MODULE_NAMES.keys())
def test_a_write_to_the_module_s_name_is_seen_beside_a_nested_one(body: str, tmp_path: Path):
    model = model_of(tmp_path, body)
    assert model.writes["bump"] == {"count", "items"}
    result = check(model, is_strict_throws=False, should_check_deadlock=False, max_states=100)
    assert result.outcome is Outcome.INVARIANT


def test_a_request_is_not_left_out_for_a_nested_function_s_name(tmp_path: Path):
    """Regression: "tla-py calls no act: it writes seen", as a nested function had a parameter of that name."""
    path = tmp_path / "model.py"
    path.write_text(
        "import contextvars\n\nseen = contextvars.ContextVar('seen')\ncount = 0\n\n\nasync def act() -> None:\n"
        "    global count\n\n    def add(seen):\n        seen.append(1)\n\n    add([])\n    count = 1\n\n\n"
        "def holds() -> bool:\n    return count < 1\n"
    )
    model = load_model(path)
    assert [action.name for action in model.actions] == ["act"]
    assert not model.skipped

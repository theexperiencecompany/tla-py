"""Which calls change state: a call that changes state is translated as a statement of its own.

A call changes state when the function writes module state, or changes an object (sets an
attribute, changes a list held in one), or creates an object (the heap grows), or calls a
function or method that does. Methods are dispatched by name at run time, so a method name
changes state when any class's method of that name does.
"""

import ast
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

# Methods of list, dict and set that change their receiver.
BUILTIN_MUTATORS = frozenset(
    {
        "add", "append", "appendleft", "clear", "difference_update", "discard", "extend",
        "extendleft", "insert", "intersection_update", "pop", "popitem", "popleft", "remove",
        "reverse", "rotate", "setdefault", "sort", "symmetric_difference_update", "update",
    }
)  # fmt: skip

FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass(frozen=True)
class Effects:
    """The module functions and the method names whose calls change state."""

    functions: frozenset[str]
    methods: frozenset[str]
    classes: frozenset[str]

    def changes_state(self, call: ast.Call) -> bool:
        func = call.func
        if isinstance(func, ast.Name):
            return func.id in self.functions or func.id in self.classes
        if isinstance(func, ast.Attribute):
            if func.attr in self.methods:
                return True
            return func.attr in BUILTIN_MUTATORS and _reaches_object(func.value)
        return False

    def must_be_statement(self, call: ast.Call) -> bool:
        """True for a call the translation runs only as a statement: one that changes state or its receiver."""
        is_mutator = isinstance(call.func, ast.Attribute) and call.func.attr in BUILTIN_MUTATORS
        return is_mutator or self.changes_state(call)


def find_effects(
    functions: Mapping[str, FunctionNode],
    methods: Mapping[str, Iterable[FunctionNode]],
    state_writers: Iterable[str],
    classes: Iterable[str],
) -> Effects:
    """Find every function and method name that changes state, through the calls between them."""
    class_names = frozenset(classes)
    changing_functions = set(state_writers)
    changing_methods: set[str] = set()
    is_changed = True
    while is_changed:
        is_changed = False
        current = Effects(frozenset(changing_functions), frozenset(changing_methods), class_names)
        for name, node in functions.items():
            if name not in changing_functions and _changes(node, current):
                changing_functions.add(name)
                is_changed = True
        for name, nodes in methods.items():
            if name not in changing_methods and any(_changes(node, current) for node in nodes):
                changing_methods.add(name)
                is_changed = True
    return Effects(frozenset(changing_functions), frozenset(changing_methods), class_names)


def _changes(node: FunctionNode, effects: Effects) -> bool:
    for sub in ast.walk(node):
        if isinstance(sub, ast.Attribute) and isinstance(sub.ctx, ast.Store | ast.Del):
            return True
        if isinstance(sub, ast.Subscript) and isinstance(sub.ctx, ast.Store | ast.Del) and _reaches_object(sub.value):
            return True
        if isinstance(sub, ast.Call) and effects.changes_state(sub):
            return True
    return False


def _reaches_object(node: ast.expr) -> bool:
    """True when a container expression goes through an attribute, so changing it changes an object."""
    while isinstance(node, ast.Subscript | ast.Attribute):
        if isinstance(node, ast.Attribute):
            return True
        node = node.value
    return False

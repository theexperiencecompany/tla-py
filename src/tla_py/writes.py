"""Which module state each function writes: by assignment, or by changing a list, dict, set or object in place.

A change in place writes every name the changed value may be shared with: line = grid[0] then
line.append(x) writes grid, and push(items) writes items when push changes its parameter in place.
"""

import ast
from collections.abc import Iterable
from dataclasses import dataclass, field

FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda
# Calls that always build a new container, so the name bound to one shares nothing.
FRESH_CALLS = frozenset({"list", "dict", "set", "sorted", "tuple", "frozenset", "len", "str", "int", "bool", "range"})


@dataclass
class _Function:
    """What one function changes itself, and the calls through which its callees may change more."""

    parameters: tuple[str, ...]
    local: frozenset[str]
    # The names each local may share a value with: the names its value was read from.
    aliases: dict[str, set[str]]
    # Names written by assignment (global) or changed in place, before their aliases are followed.
    changed: set[str]
    # Each call to a module function: the callee, and the names each positional argument may share.
    calls: list[tuple[str, list[set[str]]]] = field(default_factory=list)

    def sharing(self, names: Iterable[str]) -> set[str]:
        """The names a value read from names may share, through the locals bound to them."""
        found: set[str] = set()
        pending = list(names)
        while pending:
            name = pending.pop()
            if name in found:
                continue
            found.add(name)
            pending.extend(self.aliases.get(name, ()))
        return found


def state_writes(
    function_nodes: dict[str, FunctionNode], state_names: frozenset[str], mutators: frozenset[str]
) -> dict[str, frozenset[str]]:
    """Return the state each function writes, itself or through the module functions it calls."""
    functions = {name: _describe(node, frozenset(function_nodes), mutators) for name, node in function_nodes.items()}
    changed = {name: function.sharing(function.changed) for name, function in functions.items()}
    is_changed = True
    while is_changed:
        is_changed = False
        for name, function in functions.items():
            for callee, arguments in function.calls:
                parameters = functions[callee].parameters
                reached = set().union(
                    *(
                        function.sharing(argument)
                        for parameter, argument in zip(parameters, arguments, strict=False)
                        if parameter in changed[callee]
                    )
                )
                reached |= {
                    name for name in changed[callee] if name in state_names and name not in functions[callee].local
                }
                if not reached <= changed[name]:
                    changed[name] |= reached
                    is_changed = True
    return {
        name: frozenset(
            written for written in changed[name] if written in state_names and written not in function.local
        )
        for name, function in functions.items()
    }


def _describe(node: FunctionNode, function_names: frozenset[str], mutators: frozenset[str]) -> _Function:
    declared_global = {name for sub in ast.walk(node) if isinstance(sub, ast.Global) for name in sub.names}
    arguments = node.args
    parameters = tuple(argument.arg for argument in [*arguments.posonlyargs, *arguments.args])
    local = set(parameters) | {argument.arg for argument in arguments.kwonlyargs}
    local |= {argument.arg for argument in (arguments.vararg, arguments.kwarg) if argument}
    local |= {
        sub.id
        for sub in ast.walk(node)
        if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store) and sub.id not in declared_global
    }
    function = _Function(parameters, frozenset(local), {}, set())
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store | ast.Del) and sub.id in declared_global:
            function.changed.add(sub.id)
        elif isinstance(sub, ast.Subscript | ast.Attribute) and isinstance(sub.ctx, ast.Store | ast.Del):
            function.changed.add(_root_name(sub))
        elif isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and sub.func.attr in mutators:
            function.changed.add(_root_name(sub.func.value))
        elif isinstance(sub, ast.AugAssign) and isinstance(sub.target, ast.Name) and sub.target.id in local:
            # += on a list changes it in place, so whatever it shares changes too.
            function.changed.add(sub.target.id)
        match sub:
            case ast.Call(func=ast.Name(id=callee), args=passed) if callee in function_names and callee not in local:
                function.calls.append((callee, [_names_read(argument) for argument in passed]))
        for target, value in _bindings(sub):
            if isinstance(target, ast.Name) and target.id in local:
                function.aliases.setdefault(target.id, set()).update(_names_read(value))
    return function


def _bindings(node: ast.AST) -> list[tuple[ast.expr, ast.expr]]:
    """The names a statement binds to values that may share what they were read from."""
    if isinstance(node, ast.Assign):
        return [(target, node.value) for target in node.targets]
    if isinstance(node, ast.AnnAssign | ast.NamedExpr) and node.value is not None:
        return [(node.target, node.value)]
    if isinstance(node, ast.For | ast.comprehension):
        return [(target, node.iter) for target in ast.walk(node.target) if isinstance(target, ast.Name)]
    return []


def _names_read(node: ast.expr) -> set[str]:
    """The names whose value an expression's value may be, or be inside: grid for grid[row], none for a
    value built fresh (a display, a copy, arithmetic, a comparison)."""
    match node:
        case ast.Name(id=name):
            return {name}
        case ast.Subscript(value=value) | ast.Attribute(value=value) | ast.Starred(value=value):
            return _names_read(value)
        case ast.NamedExpr(value=value):
            return _names_read(value)
        case ast.IfExp(body=body, orelse=orelse):
            return _names_read(body) | _names_read(orelse)
        case ast.BoolOp(values=values):
            return set().union(*(_names_read(value) for value in values))
        case ast.Call(func=ast.Name(id=name)) if name in FRESH_CALLS:
            return set()
        case ast.Call(func=ast.Attribute(attr="copy")):
            return set()
        case ast.Call(func=func, args=args, keywords=keywords):
            # A method may return one of its receiver's items, and a function one of its arguments.
            received = _names_read(func.value) if isinstance(func, ast.Attribute) else set()
            passed = [*args, *(keyword.value for keyword in keywords)]
            return received.union(*(_names_read(argument) for argument in passed))
    return set()


def _root_name(node: ast.expr) -> str:
    while isinstance(node, ast.Subscript | ast.Attribute):
        node = node.value
    return node.id if isinstance(node, ast.Name) else ""

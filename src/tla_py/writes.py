"""Which module state each function writes: by assignment, or by changing a list, dict, set or object in place.

A change in place writes every name the changed value may be shared with: line = grid[0] then
line.append(x) writes grid, and push(items) writes items when push changes its parameter in place.
"""

import ast
import copy
from collections.abc import Iterable
from dataclasses import dataclass, field

FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda
# Calls that always build a new container, so the name bound to one shares nothing.
FRESH_CALLS = frozenset({"list", "dict", "set", "sorted", "tuple", "frozenset", "len", "str", "int", "bool", "range"})


@dataclass
class _Function:
    """What one function changes itself, and the calls through which its callees may change more."""

    parameters: tuple[str, ...]
    # The names each local may share a value with: the names its value was read from.
    aliases: dict[str, set[str]]
    # Names written by assignment (global) or changed in place, before their aliases are followed.
    changed: set[str]
    # Each call to a module function, by the function's name.
    calls: list[tuple[str, ast.Call]] = field(default_factory=list)

    def share(self, name: str, value: ast.expr) -> None:
        """Note that a name is bound to a value that may be, or be inside, what the value was read from."""
        self.aliases.setdefault(name, set()).update(_names_read(value))

    def pass_into(self, parameters: tuple[str, ...], call: ast.Call) -> None:
        for parameter, argument in _passed(parameters, call):
            self.share(parameter, argument)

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
            for callee, call in function.calls:
                reached = set().union(
                    *(
                        function.sharing(_names_read(argument))
                        for parameter, argument in _passed(functions[callee].parameters, call)
                        if parameter in changed[callee]
                    )
                )
                reached |= changed[callee] & state_names
                if not reached <= changed[name]:
                    changed[name] |= reached
                    is_changed = True
    return {name: frozenset(changed[name] & state_names) for name in functions}


def _describe(node: FunctionNode, function_names: frozenset[str], mutators: frozenset[str]) -> _Function:
    node = _Apart().visit(copy.deepcopy(node))
    # Every name a function binds has OWN in it now, so any other is the module's.
    nested = {
        sub.name: _parameters(sub) for sub in ast.walk(node) if isinstance(sub, ast.FunctionDef | ast.AsyncFunctionDef)
    }
    function = _Function(_parameters(node), {}, set())
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store | ast.Del) and OWN not in sub.id:
            function.changed.add(sub.id)
        elif isinstance(sub, ast.Subscript | ast.Attribute) and isinstance(sub.ctx, ast.Store | ast.Del):
            function.changed.add(_root_name(sub))
        elif isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and sub.func.attr in mutators:
            function.changed.add(_root_name(sub.func.value))
        elif isinstance(sub, ast.AugAssign) and isinstance(sub.target, ast.Name):
            # += on a list changes it in place, so whatever it shares changes too.
            function.changed.add(sub.target.id)
        match sub:
            case ast.Call(func=ast.Name(id=callee)) if callee in function_names:
                function.calls.append((callee, sub))
            case ast.Call(func=ast.Lambda() as called):
                function.pass_into(_parameters(called), sub)
            case ast.Call(func=ast.Name(id=callee)):
                function.pass_into(nested.get(callee, ()), sub)
        for target, value in _bindings(sub):
            if isinstance(target, ast.Name):
                function.share(target.id, value)
    return function


# Stands between a name and the number of the function that binds it, which no name in a file can have.
OWN = "@"


def _parameters(node: FunctionNode) -> tuple[str, ...]:
    return tuple(argument.arg for argument in [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs])


def _passed(parameters: tuple[str, ...], call: ast.Call) -> list[tuple[str, ast.expr]]:
    """Each parameter a call fills, by position or by name, and what with."""
    by_name = {parameter.partition(OWN)[0]: parameter for parameter in parameters}
    named = [(by_name[item.arg], item.value) for item in call.keywords if item.arg in by_name]
    return [*zip(parameters, call.args, strict=False), *named]


class _Apart(ast.NodeTransformer):
    """Give the names each function, lambda, comprehension and class body binds a name no other one has."""

    def __init__(self) -> None:
        # The scopes around the node visited, innermost last: whether it is a class body, and its names.
        self.scopes: list[tuple[bool, dict[str, str]]] = []
        self.count = 0

    def _name(self, name: str) -> str:
        for depth, (is_class, names) in enumerate(reversed(self.scopes)):
            # What a class body binds is not seen by the functions in it.
            if name in names and (depth == 0 or not is_class):
                return names[name]
        return name

    def _enter(self, bound: set[str], of_the_module: set[str], *, is_class: bool = False) -> None:
        self.count += 1
        names = {name: f"{name}{OWN}{self.count}" for name in bound - of_the_module}
        self.scopes.append((is_class, names | {name: name for name in of_the_module}))

    def visit_Name(self, node: ast.Name) -> ast.Name:
        node.id = self._name(node.id)
        return node

    def visit_arg(self, node: ast.arg) -> ast.arg:
        node.arg = self._name(node.arg)
        return node

    def _function(self, node: FunctionNode) -> FunctionNode:
        # Decorators and defaults run where the function is made, outside it.
        node.args.defaults = [self.visit(item) for item in node.args.defaults]
        node.args.kw_defaults = [item and self.visit(item) for item in node.args.kw_defaults]
        if isinstance(node, ast.Lambda):
            self._enter({item.arg for item in ast.walk(node.args) if isinstance(item, ast.arg)}, set())
            node.body = self.visit(node.body)
        else:
            node.decorator_list = [self.visit(item) for item in node.decorator_list]
            node.name = self._name(node.name)
            parameters = {item.arg for item in ast.walk(node.args) if isinstance(item, ast.arg)}
            bound, declared = _bound_in(node.body)
            self._enter(parameters | bound, declared)
            node.body = [self.visit(item) for item in node.body]
        for item in ast.walk(node.args):
            if isinstance(item, ast.arg):
                self.visit_arg(item)
        self.scopes.pop()
        return node

    visit_FunctionDef = visit_AsyncFunctionDef = visit_Lambda = _function

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.ClassDef:
        node.decorator_list = [self.visit(item) for item in node.decorator_list]
        node.bases = [self.visit(item) for item in node.bases]
        node.name = self._name(node.name)
        bound, declared = _bound_in(node.body)
        self._enter(bound, declared, is_class=True)
        node.body = [self.visit(item) for item in node.body]
        self.scopes.pop()
        return node

    def _comprehension(self, node: ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp) -> ast.AST:
        # The first thing it goes through is read outside it.
        first, node.generators[0].iter = self.visit(node.generators[0].iter), ast.Constant(None)
        targets = [item for part in node.generators for item in ast.walk(part.target)]
        self._enter({item.id for item in targets if isinstance(item, ast.Name)}, set())
        self.generic_visit(node)
        self.scopes.pop()
        node.generators[0].iter = first
        return node

    visit_ListComp = visit_SetComp = visit_DictComp = visit_GeneratorExp = _comprehension


def _bound_in(body: list[ast.stmt]) -> tuple[set[str], set[str]]:
    """The names statements bind, though not in a function or class of theirs; and those they say are the module's."""
    bound: set[str] = set()
    declared: set[str] = set()
    outer: set[str] = set()
    pending: list[ast.AST] = list(body)
    while pending:
        node = pending.pop()
        match node:
            case ast.Global(names=names):
                declared.update(names)
            case ast.Nonlocal(names=names):
                outer.update(names)
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
                bound.add(name)
                continue
            case ast.Lambda():
                continue
            case ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp():
                # Only := reaches out of one.
                bound.update(item.target.id for item in ast.walk(node) if isinstance(item, ast.NamedExpr))
                continue
            case ast.Name(id=name, ctx=ast.Store() | ast.Del()):
                bound.add(name)
            case ast.ExceptHandler(name=str(name)):
                bound.add(name)
            case ast.Import(names=aliases) | ast.ImportFrom(names=aliases):
                bound.update((alias.asname or alias.name).partition(".")[0] for alias in aliases)
            case ast.MatchAs(name=str(name)) | ast.MatchStar(name=str(name)) | ast.MatchMapping(rest=str(name)):
                bound.add(name)
        pending += ast.iter_child_nodes(node)
    return bound - outer - declared, declared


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

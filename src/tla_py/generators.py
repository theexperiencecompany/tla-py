"""Generator functions, run eagerly: the body runs to its end at the call, collecting what it yields.

A generator that changes no state yields the same items whenever its body runs, so running it at the
call gives what a consumer that uses it up at once would see. tla-py translates a generator call only
where it is used up at once (a for loop, a comprehension, list(...) and the other consumers below), and
a generator that changes state is refused. A generator that raises after yielding keeps its items and
the exception: a for loop runs over the items, then raises it, as Python does.
"""

import ast
import copy

from tla_py.errors import TranslationError

# The local a lowered generator collects its items in.
YIELDED = "_tlapy_yielded"
ITEM = "_tlapy_item"
# Calls that use up an iterable argument at once.
CONSUMERS = frozenset({"list", "tuple", "set", "frozenset", "sorted", "sum", "any", "all", "min", "max", "dict"})
NESTED = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)


def own_nodes(node: ast.AST) -> list[ast.AST]:
    """Every node of a function's own body, not of the functions, lambdas or classes nested in it."""
    found = []
    stack = list(ast.iter_child_nodes(node))
    while stack:
        current = stack.pop()
        found.append(current)
        if not isinstance(current, NESTED):
            stack.extend(ast.iter_child_nodes(current))
    return found


def is_async_generator(node: ast.AST) -> bool:
    return isinstance(node, ast.AsyncFunctionDef) and any(isinstance(sub, ast.Yield) for sub in own_nodes(node))


def is_generator(node: ast.AST) -> bool:
    return isinstance(node, ast.FunctionDef) and any(
        isinstance(sub, ast.Yield | ast.YieldFrom) for sub in own_nodes(node)
    )


def lower(node: ast.FunctionDef) -> ast.FunctionDef:
    """The generator as a function that collects what it yields in YIELDED: yield v appends v, yield from it
    appends each item of it. A yield whose value the body uses, and return with a value, are refused."""
    lowered = copy.deepcopy(node)
    for sub in own_nodes(lowered):
        if isinstance(sub, ast.Return) and sub.value is not None:
            raise TranslationError(f"tla-py doesn't translate return with a value in a generator (line {sub.lineno})")
    lowered.body = [_collector(lowered), *_lowered_block(lowered.body)]
    return ast.fix_missing_locations(lowered)


def _collector(node: ast.FunctionDef) -> ast.stmt:
    target = ast.Name(id=YIELDED, ctx=ast.Store())
    return ast.copy_location(ast.Assign(targets=[target], value=ast.List(elts=[], ctx=ast.Load())), node.body[0])


def _append(value: ast.expr, at: ast.stmt) -> ast.stmt:
    call = ast.Call(
        func=ast.Attribute(value=ast.Name(id=YIELDED, ctx=ast.Load()), attr="append", ctx=ast.Load()),
        args=[value],
        keywords=[],
    )
    return ast.fix_missing_locations(ast.copy_location(ast.Expr(value=call), at))


def _lowered_block(body: list[ast.stmt]) -> list[ast.stmt]:
    out: list[ast.stmt] = []
    for statement in body:
        if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Yield):
            value = statement.value.value or ast.Constant(value=None)
            out.append(_append(value, statement))
        elif isinstance(statement, ast.Expr) and isinstance(statement.value, ast.YieldFrom):
            loop = ast.For(
                target=ast.Name(id=ITEM, ctx=ast.Store()),
                iter=statement.value.value,
                body=[_append(ast.Name(id=ITEM, ctx=ast.Load()), statement)],
                orelse=[],
            )
            out.append(ast.fix_missing_locations(ast.copy_location(loop, statement)))
        else:
            for field in ("body", "orelse", "finalbody"):
                if isinstance(getattr(statement, field, None), list):
                    setattr(statement, field, _lowered_block(getattr(statement, field)))
            for handler in getattr(statement, "handlers", []):
                handler.body = _lowered_block(handler.body)
            if any(isinstance(sub, ast.Yield | ast.YieldFrom) for sub in _shallow(statement)):
                raise TranslationError(
                    f"tla-py translates yield only as a statement of its own, not as a value (line {statement.lineno})"
                )
            out.append(statement)
    return out


def _shallow(statement: ast.stmt) -> list[ast.AST]:
    """The nodes of a statement outside its nested statement blocks."""
    found = []
    stack = [
        child for name, child in ast.iter_fields(statement) if name not in ("body", "orelse", "finalbody", "handlers")
    ]
    while stack:
        current = stack.pop()
        if isinstance(current, list):
            stack.extend(current)
        elif isinstance(current, ast.AST) and not isinstance(current, NESTED):
            found.append(current)
            stack.extend(ast.iter_child_nodes(current))
    return found


def misplaced_call(node: ast.AST, generators: frozenset[str]) -> ast.Call | None:
    """A call to one of the generators (a function name, or a method name) not used up at once, or None."""
    allowed: set[int] = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.For | ast.comprehension):
            allowed.add(id(sub.iter))
        elif isinstance(sub, ast.Starred | ast.YieldFrom):
            allowed.add(id(sub.value))
        elif isinstance(sub, ast.Call) and len(sub.args) >= 1:
            consumer = isinstance(sub.func, ast.Name) and sub.func.id in CONSUMERS
            joined = isinstance(sub.func, ast.Attribute) and sub.func.attr == "join"
            if consumer or joined:
                allowed.add(id(sub.args[0]))
    for sub in ast.walk(node):
        if not isinstance(sub, ast.Call) or id(sub) in allowed:
            continue
        called = sub.func.id if isinstance(sub.func, ast.Name) else getattr(sub.func, "attr", None)
        if called in generators:
            return sub
    return None

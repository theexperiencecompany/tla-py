"""Rewrite an assignment expression (x := value) that runs before anything else in its statement.

Such a walrus binds x before any other part of the statement is evaluated, so binding it in a
statement of its own first is the same program: `if (m := f()) is not None:` becomes `m = f()` then
`if m is not None:`. A walrus anywhere else (after a read that may raise, inside a short-circuited
operand, in a comprehension) is left for the translator to refuse.
"""

import ast
import copy


def first_evaluated(node: ast.expr) -> ast.expr:
    """The subexpression Python evaluates first when it evaluates node."""
    match node:
        case ast.BinOp(left=inner) | ast.Compare(left=inner) | ast.UnaryOp(operand=inner):
            return first_evaluated(inner)
        case ast.BoolOp(values=[inner, *_]) | ast.IfExp(test=inner) | ast.Await(value=inner):
            return first_evaluated(inner)
        case ast.Call(func=inner) | ast.Attribute(value=inner) | ast.Subscript(value=inner) | ast.Starred(value=inner):
            return first_evaluated(inner)
        case ast.List(elts=[inner, *_]) | ast.Tuple(elts=[inner, *_]) | ast.Set(elts=[inner, *_]):
            return first_evaluated(inner)
    return node


def has_walrus(node: ast.AST) -> bool:
    return any(isinstance(sub, ast.NamedExpr) for sub in ast.walk(node))


def hoist(statement: ast.stmt) -> list[ast.stmt] | None:
    """The statement with its one leading walrus bound first; None when it has no walrus that can move."""
    if isinstance(statement, ast.While):
        return _hoist_while(statement)
    if not isinstance(statement, ast.If | ast.Assign | ast.Expr | ast.Return) or (
        isinstance(statement, ast.Return) and statement.value is None
    ):
        return None
    rewritten = copy.deepcopy(statement)
    field = "test" if isinstance(rewritten, ast.If) else "value"
    expression = getattr(rewritten, field)
    binding = _bind_first(expression)
    if binding is None:
        return None
    assign, replacement = binding
    setattr(rewritten, field, _replace(expression, replacement))
    return [assign, rewritten]


def _hoist_while(loop: ast.While) -> list[ast.stmt] | None:
    """while (x := v) op y: body runs as while True: x = v; if not (x op y): break; body."""
    if loop.orelse:
        return None
    binding = _bind_first(copy.deepcopy(loop.test))
    if binding is None:
        return None
    assign, replacement = binding
    test = _replace(copy.deepcopy(loop.test), replacement)
    stop = ast.If(test=ast.UnaryOp(op=ast.Not(), operand=test), body=[ast.Break()], orelse=[])
    rewritten = ast.While(test=ast.Constant(value=True), body=[assign, stop, *loop.body], orelse=[])
    for node in (stop, rewritten, *ast.walk(stop)):
        ast.copy_location(node, loop)
    return [ast.copy_location(rewritten, loop)]


def _bind_first(expression: ast.expr) -> tuple[ast.Assign, ast.NamedExpr] | None:
    walruses = [sub for sub in ast.walk(expression) if isinstance(sub, ast.NamedExpr)]
    first = first_evaluated(expression)
    if len(walruses) != 1 or first is not walruses[0] or has_walrus(first.value):
        return None
    target = ast.Name(id=first.target.id, ctx=ast.Store())
    assign = ast.Assign(targets=[target], value=first.value)
    ast.copy_location(target, first)
    return ast.copy_location(assign, first), first


def _replace(expression: ast.expr, walrus: ast.NamedExpr) -> ast.expr:
    """expression with the walrus read back as its name."""
    name = ast.copy_location(ast.Name(id=walrus.target.id, ctx=ast.Load()), walrus)
    if expression is walrus:
        return name
    for parent in ast.walk(expression):
        for field, value in ast.iter_fields(parent):
            if value is walrus:
                setattr(parent, field, name)
            elif isinstance(value, list) and any(item is walrus for item in value):
                setattr(parent, field, [name if item is walrus else item for item in value])
    return expression

"""The statements a module runs at its top level, including those inside its top-level if, try and with blocks.

A function, class or variable a module defines under `if TYPE_CHECKING:`, `if os.environ...:` or `try:` is as
much the module's as one defined at the top; skipping it would check the module without it and say nothing.
Where two branches define one name, the module object decides which definition is live.
"""

import ast
import inspect
import types

DEFINITIONS = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef


def module_statements(tree: ast.Module) -> list[ast.stmt]:
    """Every statement at the module's top level, and those nested in its top-level compound blocks."""
    found: list[ast.stmt] = []

    def visit(body: list[ast.stmt]) -> None:
        for statement in body:
            found.append(statement)
            if isinstance(statement, ast.If):
                visit(statement.body)
                visit(statement.orelse)
            elif isinstance(statement, ast.Try | ast.TryStar):
                visit(statement.body)
                for handler in statement.handlers:
                    visit(handler.body)
                visit(statement.orelse)
                visit(statement.finalbody)
            elif isinstance(statement, ast.With):
                visit(statement.body)

    visit(tree.body)
    return found


def live_definitions(tree: ast.Module, module: types.ModuleType) -> list[ast.stmt]:
    """The module's statements, with each def or class kept only where it is the one the module holds."""
    statements = module_statements(tree)
    counts: dict[str, int] = {}
    for statement in statements:
        if isinstance(statement, DEFINITIONS):
            counts[statement.name] = counts.get(statement.name, 0) + 1
    return [
        statement
        for statement in statements
        if not isinstance(statement, DEFINITIONS)
        or (statement.name in vars(module) and (counts[statement.name] == 1 or _is_live(statement, module)))
    ]


def _is_live(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef, module: types.ModuleType) -> bool:
    """Of several definitions of one name, is this the one the module object came from?"""
    value = inspect.unwrap(vars(module)[node.name]) if callable(vars(module)[node.name]) else None
    lines = {node.lineno, *(decorator.lineno for decorator in node.decorator_list)}
    code = getattr(value, "__code__", None)
    if code is not None:
        return code.co_firstlineno in lines
    if isinstance(value, type):
        try:
            return inspect.getsourcelines(value)[1] in lines
        except (OSError, TypeError):
            return False
    return False

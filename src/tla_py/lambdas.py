"""Lambdas kept as values: each becomes a module function, and the lambda a closure over it.

`shift = lambda x: x + offset` inside a function becomes the function
`_tlapy_lambda1(offset, x): return x + offset`, and the lambda expression the closure marker
`__tlapy_closure__("_tlapy_lambda1", offset)`, which the translator turns into a function value
that carries the captured values. Calling the value runs the function with the captured values
first. A captured name is read when the lambda is made, which is what Python's closure reads only
when nothing binds the name again afterwards: a name bound more than once, a loop variable, or one
the lambda's own statement binds is refused. A lambda given as key= stays where it is: the
translator reads it as a key function directly.
"""

import ast
import inspect
import itertools
from collections.abc import Callable
from dataclasses import dataclass

from tla_py.errors import TranslationError

CLOSURE = "__tlapy_closure__"
# What a lambda tla-py can't lift becomes: translating it raises its reason.
REFUSED = "__tlapy_refused_lambda__"
LAMBDA_PREFIX = "_tlapy_lambda"
SIMPLE_STATEMENTS = (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Expr, ast.Return)


@dataclass(frozen=True)
class Lifted:
    """A lambda as a module function: its captured names are its first parameters."""

    node: ast.FunctionDef
    captures: int


def lift_lambdas(functions: list[ast.FunctionDef | ast.AsyncFunctionDef]) -> dict[str, Lifted]:
    """Rewrite each function's value lambdas in place; return the module functions they became, by name."""
    counter = itertools.count(1)
    lifted: dict[str, Lifted] = {}
    for function in functions:
        _Lifter(function, counter, lifted).visit(function)
    return lifted


class _Lifter(ast.NodeTransformer):
    def __init__(
        self,
        function: ast.FunctionDef | ast.AsyncFunctionDef,
        counter: "itertools.count[int]",
        lifted: dict[str, Lifted],
    ) -> None:
        self.function = function
        self.counter = counter
        self.lifted = lifted
        self.enclosing: list[set[str]] = []
        declared = {
            name for sub in ast.walk(function) if isinstance(sub, ast.Global | ast.Nonlocal) for name in sub.names
        }
        arguments = function.args
        self.params = {
            arg.arg
            for arg in [
                *arguments.posonlyargs,
                *arguments.args,
                *arguments.kwonlyargs,
                arguments.vararg,
                arguments.kwarg,
            ]
            if arg is not None
        }
        self.bindings: dict[str, list[ast.AST]] = {}
        for sub in ast.walk(function):
            if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store | ast.Del) and sub.id not in declared:
                self.bindings.setdefault(sub.id, []).append(sub)
        self.loop_targets = {
            sub.id
            for loop in ast.walk(function)
            if isinstance(loop, ast.For | ast.AsyncFor | ast.comprehension)
            for sub in ast.walk(loop.target)
            if isinstance(sub, ast.Name)
        }
        self.locals = (self.params | set(self.bindings)) - declared

    def visit_Call(self, node: ast.Call) -> ast.AST:
        # key=lambda ...: the translator reads it as a key function where it stands.
        keys = [keyword for keyword in node.keywords if keyword.arg == "key" and isinstance(keyword.value, ast.Lambda)]
        for keyword in node.keywords:
            if keyword not in keys:
                keyword.value = self.visit(keyword.value)
        for keyword in keys:
            keyword.value.body = self.visit(keyword.value.body)
        node.func = self.visit(node.func)
        node.args = [self.visit(argument) for argument in node.args]
        return node

    def visit_Lambda(self, node: ast.Lambda) -> ast.AST:
        try:
            return self._lift(node)
        except TranslationError as error:
            # Refused where it is translated, not here: library code with such a lambda stops the check only
            # when the statement holding it runs.
            marker = ast.Call(
                func=ast.Name(id=REFUSED, ctx=ast.Load()), args=[ast.Constant(value=str(error))], keywords=[]
            )
            return ast.fix_missing_locations(ast.copy_location(marker, node))

    def _lift(self, node: ast.Lambda) -> ast.AST:
        arguments = node.args
        own = {arg.arg for arg in arguments.args}
        outer = set().union(*self.enclosing)
        if any(isinstance(sub, ast.Name) and sub.id in outer - own for sub in ast.walk(node.body)):
            raise TranslationError(
                f"tla-py doesn't translate a lambda that reads another lambda's parameter (line {node.lineno})"
            )
        self.enclosing.append(own)
        node.body = self.visit(node.body)
        self.enclosing.pop()
        if arguments.vararg or arguments.kwarg or arguments.kwonlyargs or arguments.posonlyargs or arguments.defaults:
            raise TranslationError(f"tla-py translates a lambda of plain parameters only (line {node.lineno})")
        captured = sorted(
            {
                sub.id
                for sub in ast.walk(node.body)
                if isinstance(sub, ast.Name) and sub.id in self.locals and sub.id not in own
            }
        )
        for name in captured:
            self._check_capturable(name, node)
        name = f"{LAMBDA_PREFIX}{next(self.counter)}"
        lifted = ast.FunctionDef(
            name=name,
            args=ast.arguments(
                posonlyargs=[],
                args=[ast.arg(arg=captured_name) for captured_name in captured] + list(arguments.args),
                kwonlyargs=[],
                kw_defaults=[],
                defaults=[],
            ),
            body=[ast.Return(value=node.body)],
            decorator_list=[],
            returns=None,
            type_params=[],
        )
        self.lifted[name] = Lifted(ast.fix_missing_locations(ast.copy_location(lifted, node)), len(captured))
        marker = ast.Call(
            func=ast.Name(id=CLOSURE, ctx=ast.Load()),
            args=[
                ast.Constant(value=name),
                *(ast.Name(id=captured_name, ctx=ast.Load()) for captured_name in captured),
            ],
            keywords=[],
        )
        return ast.fix_missing_locations(ast.copy_location(marker, node))

    def _check_capturable(self, name: str, node: ast.Lambda) -> None:
        bindings = self.bindings.get(name, [])
        rebound = len(bindings) > (0 if name in self.params else 1) or name in self.loop_targets
        # Bound by the lambda's own statement, or later: the closure would read a value made after it.
        late = any(getattr(binding, "lineno", 0) > node.lineno for binding in bindings) or any(
            isinstance(statement, SIMPLE_STATEMENTS) and _encloses(statement, node) and _encloses(statement, binding)
            for statement in ast.walk(self.function)
            for binding in bindings
        )
        if rebound or late:
            raise TranslationError(
                f"tla-py translates a lambda that reads {name} only when nothing binds {name} again: a closure "
                f"reads it when it is called (line {node.lineno})"
            )


def _encloses(outer: ast.AST, inner: ast.AST) -> bool:
    return any(sub is inner for sub in ast.walk(outer))


def signature_of(node: ast.FunctionDef) -> Callable[..., object]:
    """A stand-in whose signature is a made function's (a lambda's, a __missing__'s), for binding a call."""

    def stand_in(*_arguments: object) -> object:
        raise AssertionError("a made function's stand-in is for its signature only")

    kind = inspect.Parameter.POSITIONAL_OR_KEYWORD
    stand_in.__signature__ = inspect.Signature([inspect.Parameter(arg.arg, kind) for arg in node.args.args])  # type: ignore[attr-defined]
    return stand_in

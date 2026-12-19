"""Move calls that change state out of expressions into statements of their own, in Python's order.

`total += make(item).size` becomes `_tlapy_t1 = make(item)` then `total += _tlapy_t1.size`.
Every operand Python evaluates before such a call is bound to a temporary first, so the
order of evaluation, and so which exception wins, is unchanged. A call that Python runs
only sometimes (after `and`/`or`, in one arm of `x if c else y`, inside a comprehension,
in a while test) can't move out of its condition, and is refused with its line.
"""

import ast
import copy
import itertools
from collections.abc import Callable

from tla_py.errors import TranslationError

TEMP_PREFIX = "_tlapy_t"


class Hoister:
    """Rewrite one function's body; is_effect says which calls must stand alone."""

    def __init__(
        self,
        is_effect: Callable[[ast.Call], bool],
        is_container_method: Callable[[ast.Call], bool],
        is_isolated: Callable[[ast.Call, ast.expr], bool],
        changed_in_place: frozenset[str] = frozenset(),
        changed_names: frozenset[str] = frozenset(),
    ) -> None:
        """is_container_method: a call that may change a list, dict or set receiver in place, which has no
        object identity to bind; is_isolated: an effect that can't change what such a receiver (the second
        argument) refers to."""
        self.is_effect = is_effect
        self.is_container_method = is_container_method
        self.is_isolated = is_isolated
        self.changed_in_place = changed_in_place
        self.changed_names = changed_names
        self.globals: set[str] = set()
        self.counter = itertools.count(1)

    def function(self, node: ast.FunctionDef) -> ast.FunctionDef:
        if not any(isinstance(sub, ast.Call) and self.is_effect(sub) for sub in ast.walk(node)):
            return node
        self.globals = {name for sub in ast.walk(node) if isinstance(sub, ast.Global) for name in sub.names}
        rewritten = copy.copy(node)
        rewritten.body = self._block(node.body)
        return ast.fix_missing_locations(rewritten)

    def _block(self, statements: list[ast.stmt]) -> list[ast.stmt]:
        result: list[ast.stmt] = []
        for statement in statements:
            prelude: list[ast.stmt] = []
            result.append(self._statement(statement, prelude))
            result[-1:-1] = prelude
        return result

    def _statement(self, node: ast.stmt, prelude: list[ast.stmt]) -> ast.stmt:
        new = copy.copy(node)
        match node:
            case ast.Expr(value=value):
                new.value = self._expr(value, prelude, is_top=True)  # type: ignore[attr-defined]
            case ast.Return(value=value) if value is not None:
                new.value = self._expr(value, prelude, is_top=True)  # type: ignore[attr-defined]
            case ast.Assign(targets=targets, value=value):
                self._refuse(targets, "the target of an assignment")
                new.value = self._expr(value, prelude, is_top=True)  # type: ignore[attr-defined]
            case ast.AnnAssign(target=target, value=value) if value is not None:
                self._refuse([target], "the target of an assignment")
                new.value = self._expr(value, prelude, is_top=True)  # type: ignore[attr-defined]
            case ast.AugAssign(target=target, value=value):
                self._refuse([target], "the target of an assignment")
                # Python reads the target before the value; only a local can't change in between.
                if self._has_effect(value) and (not isinstance(target, ast.Name) or target.id in self.globals):
                    raise self._error(
                        "an augmented assignment to an attribute or item whose value changes state", value
                    )
                new.value = self._expr(value, prelude, is_top=False)  # type: ignore[attr-defined]
            case ast.If(test=test, body=body, orelse=orelse):
                new.test = self._expr(test, prelude, is_top=False)  # type: ignore[attr-defined]
                new.body, new.orelse = self._block(body), self._block(orelse)  # type: ignore[attr-defined]
            case ast.While(test=test, body=body, orelse=orelse):
                self._refuse([test], "a while test, which runs again on every pass")
                new.body, new.orelse = self._block(body), self._block(orelse)  # type: ignore[attr-defined]
            case ast.For(target=target, iter=iterable, body=body, orelse=orelse):
                self._refuse([target], "a for target")
                new.iter = self._expr(iterable, prelude, is_top=False)  # type: ignore[attr-defined]
                new.body, new.orelse = self._block(body), self._block(orelse)  # type: ignore[attr-defined]
            case ast.Assert(test=test, msg=message):
                self._refuse([message] if message else [], "an assert message, which runs only when it fails")
                new.test = self._expr(test, prelude, is_top=False)  # type: ignore[attr-defined]
            case ast.Raise(exc=exc, cause=cause):
                self._refuse([cause] if cause else [], "a raise cause")
                if exc is not None:
                    new.exc = self._expr(exc, prelude, is_top=False)  # type: ignore[attr-defined]
            case ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody):
                new.body, new.orelse = self._block(body), self._block(orelse)  # type: ignore[attr-defined]
                new.finalbody = self._block(finalbody)  # type: ignore[attr-defined]
                new.handlers = [self._handler(handler) for handler in handlers]  # type: ignore[attr-defined]
            case ast.Delete(targets=targets):
                self._refuse(targets, "a del target")
        return new

    def _handler(self, handler: ast.ExceptHandler) -> ast.ExceptHandler:
        new = copy.copy(handler)
        new.body = self._block(handler.body)
        return new

    def _has_effect(self, node: ast.AST) -> bool:
        return any(isinstance(sub, ast.Call) and self.is_effect(sub) for sub in ast.walk(node))

    def _refuse(self, nodes: list[ast.expr], where: str) -> None:
        for node in nodes:
            if self._has_effect(node):
                raise self._error(f"a call that changes state in {where}", node)

    def _error(self, what: str, node: ast.AST) -> TranslationError:
        return TranslationError(
            f"tla-py can't translate {what} (line {getattr(node, 'lineno', '?')}); call it in a statement of its own"
        )

    def _arm(self, value: ast.expr, name: str) -> list[ast.stmt]:
        """The statements that run one conditional arm and bind its value to name."""
        statements: list[ast.stmt] = []
        result = self._expr(value, statements, is_top=True)
        bound = ast.Assign(targets=[ast.Name(id=name, ctx=ast.Store())], value=result)
        statements.append(ast.fix_missing_locations(ast.copy_location(bound, value)))
        return statements

    def _bind(self, value: ast.expr, prelude: list[ast.stmt]) -> ast.Name:
        name = f"{TEMP_PREFIX}{next(self.counter)}"
        line = getattr(value, "lineno", 1)
        prelude.append(ast.Assign(targets=[ast.Name(id=name, ctx=ast.Store())], value=value, lineno=line))
        return ast.Name(id=name, ctx=ast.Load(), lineno=line)

    def _expr(self, node: ast.expr, prelude: list[ast.stmt], *, is_top: bool) -> ast.expr:
        """Return node with every state-changing call bound to a temporary before it; is_top lets node itself stay."""
        if not self._has_effect(node):
            return node
        match node:
            case ast.Call():
                return self._call(node, prelude, is_top=is_top)
            case ast.BoolOp(op=op, values=[first, *rest]):
                if not any(self._has_effect(value) for value in rest):
                    new = copy.copy(node)
                    new.values = [self._expr(first, prelude, is_top=False), *rest]
                    return new
                # The right side runs only when the left doesn't decide: an if statement, as Python runs it.
                result = self._bind(self._expr(first, prelude, is_top=False), prelude)
                tail = rest[0] if len(rest) == 1 else ast.BoolOp(op=op, values=rest, lineno=rest[0].lineno)
                decided = result if isinstance(op, ast.And) else ast.UnaryOp(op=ast.Not(), operand=result)
                branch = ast.If(test=decided, body=self._arm(tail, result.id), orelse=[])
                prelude.append(ast.fix_missing_locations(ast.copy_location(branch, node)))
                return ast.copy_location(ast.Name(id=result.id, ctx=ast.Load()), node)
            case ast.IfExp(test=test, body=body, orelse=orelse):
                new = copy.copy(node)
                new.test = self._expr(test, prelude, is_top=False)
                if not (self._has_effect(body) or self._has_effect(orelse)):
                    return new
                # Only the arm the test picks runs: an if statement that binds the arm's value.
                name = f"{TEMP_PREFIX}{next(self.counter)}"
                branch = ast.If(test=new.test, body=self._arm(body, name), orelse=self._arm(orelse, name))
                prelude.append(ast.fix_missing_locations(ast.copy_location(branch, node)))
                return ast.copy_location(ast.Name(id=name, ctx=ast.Load()), node)
            case ast.NamedExpr(target=target, value=value):
                # (x := f()) binds x, then is x: the binding is a statement of its own, in Python's order.
                bound = ast.Assign(targets=[target], value=self._expr(value, prelude, is_top=True))
                prelude.append(ast.fix_missing_locations(ast.copy_location(bound, node)))
                return ast.copy_location(ast.Name(id=target.id, ctx=ast.Load()), node)
            case ast.Compare(left=left, comparators=[first, *rest]):
                self._refuse(rest, "a chained comparison, whose later parts run only sometimes")
                new = copy.copy(node)
                new.left, first_new = self._operands([left, first], prelude)
                new.comparators = [first_new, *rest]
                return new
            case ast.BinOp(left=left, right=right):
                new = copy.copy(node)
                new.left, new.right = self._operands([left, right], prelude)
                return new
            case ast.UnaryOp(operand=operand):
                new = copy.copy(node)
                new.operand = self._expr(operand, prelude, is_top=False)
                return new
            case ast.Attribute(value=value):
                new = copy.copy(node)
                new.value = self._expr(value, prelude, is_top=False)
                return new
            case ast.Subscript(value=value, slice=key):
                new = copy.copy(node)
                new.value, new.slice = self._operands([value, key], prelude)
                return new
            case ast.List(elts=elements) | ast.Tuple(elts=elements) | ast.Set(elts=elements):
                new = copy.copy(node)
                new.elts = self._operands(elements, prelude)
                return new
            case ast.Dict(keys=keys, values=values) if all(key is not None for key in keys):
                new = copy.copy(node)
                flat = self._operands([item for pair in zip(keys, values, strict=True) for item in pair], prelude)
                new.keys, new.values = flat[0::2], flat[1::2]
                return new
            case ast.JoinedStr(values=parts):
                new = copy.copy(node)
                new.values = self._operands(parts, prelude)
                return new
            case ast.FormattedValue(value=value):
                new = copy.copy(node)
                new.value = self._expr(value, prelude, is_top=False)
                return new
        raise self._error(f"a call that changes state inside {type(node).__name__}", node)

    def _call(self, node: ast.Call, prelude: list[ast.stmt], *, is_top: bool) -> ast.expr:
        new = copy.copy(node)
        receiver = [node.func.value] if isinstance(node.func, ast.Attribute) else []
        if receiver and self.is_container_method(node):
            # Python reads the receiver first; a copy in a temporary would be changed instead of the container.
            effects = [sub for argument in [*node.args, *node.keywords] for sub in ast.walk(argument)]
            if self._has_effect(receiver[0]) or any(
                isinstance(sub, ast.Call) and self.is_effect(sub) and not self.is_isolated(sub, receiver[0])
                for sub in effects
            ):
                raise self._error(f"a call that changes state in the arguments of .{node.func.attr}", node)  # type: ignore[attr-defined]
            receiver = []
        ordered = sorted(
            [*node.args, *(keyword.value for keyword in node.keywords)], key=lambda item: (item.lineno, item.col_offset)
        )
        values = self._operands([*receiver, *ordered], prelude)
        replaced = dict(zip((id(item) for item in [*receiver, *ordered]), values, strict=True))
        if receiver:
            new.func = copy.copy(node.func)
            new.func.value = replaced[id(node.func.value)]  # type: ignore[attr-defined]
        new.args = [replaced[id(argument)] for argument in node.args]
        new.keywords = [ast.keyword(arg=keyword.arg, value=replaced[id(keyword.value)]) for keyword in node.keywords]
        if self.is_effect(node) and not is_top:
            return self._bind(new, prelude)
        return new

    def _check_held(self, operand: ast.expr, effects: list[ast.Call]) -> None:
        """An operand read before a state change holds a copy in TLA+; refuse when the change could alter it."""
        reads_container = any(
            (isinstance(sub, ast.Attribute) and sub.attr in self.changed_in_place)
            or (isinstance(sub, ast.Name) and sub.id in self.changed_names)
            for sub in ast.walk(operand)
        )
        if reads_container and not all(self.is_isolated(effect, operand) for effect in effects):
            raise self._error("a call that changes state after reading a container it may change", operand)

    def _operands(self, children: list[ast.expr], prelude: list[ast.stmt]) -> list[ast.expr]:
        """Rewrite children evaluated left to right; bind each one evaluated before a later state change."""
        last = max((index for index, child in enumerate(children) if self._has_effect(child)), default=-1)
        later_effects = [
            sub
            for child in children[1:]
            for sub in ast.walk(child)
            if isinstance(sub, ast.Call) and self.is_effect(sub)
        ]
        result = []
        for index, child in enumerate(children):
            rewritten = self._expr(child, prelude, is_top=False)
            if index < last and not isinstance(rewritten, ast.Constant):
                self._check_held(child, later_effects)
                rewritten = self._bind(rewritten, prelude)
            result.append(rewritten)
        return result

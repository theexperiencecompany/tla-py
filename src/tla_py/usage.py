"""How a function uses each of its parameters, read from its source: what the value must be able to do.

A Use is a tree. rows[0]["id"].strip() says rows has items, an item has the key "id", and what is there has
strip(). It follows a value through other names, loops, the attribute a constructor keeps it in, and the
functions of the project it is passed to.
"""

import ast
import dis
import functools
import inspect
import operator
import re
import sys
import types
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any

from tla_py.patterns import examples

FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef
# How far a value is followed into the functions it is passed to.
MAX_CALLS_DEEP = 3
_COMPARED = (ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn, ast.Is, ast.IsNot)


@dataclass
class Use:
    """Everything one value is asked to do."""

    attributes: dict[str, "Use"] = field(default_factory=dict)
    keys: dict[str, "Use"] = field(default_factory=dict)
    items: "Use | None" = None
    # Operations by how they read, each one able to be tried on an example.
    operations: dict[str, Callable[[Any], object]] = field(default_factory=dict)
    # Constants it is compared with, and the ones a method such as startswith gets.
    literals: list[object] = field(default_factory=list)
    # What is computed from it, as x.lower() or int(x), and its length: what these are compared with says what to try.
    computed: "Use | None" = None
    length: "Use | None" = None
    # Types an isinstance check names, and the hints of the parameters it is passed to.
    types: list[object] = field(default_factory=list)
    # What failed calls taught: keys that must be there, and types it can't be.
    required: set[str] = field(default_factory=set)
    rejected: set[type] = field(default_factory=set)
    # Handed to code that can't be read: what is known may not be all it needs.
    escapes: bool = False

    def attribute(self, name: str) -> "Use":
        return self.attributes.setdefault(name, Use())

    def key(self, name: str) -> "Use":
        return self.keys.setdefault(name, Use())

    def item(self) -> "Use":
        if self.items is None:
            self.items = Use()
        return self.items

    def outcome(self) -> "Use":
        if self.computed is None:
            self.computed = Use()
        return self.computed

    def size(self) -> "Use":
        if self.length is None:
            self.length = Use()
        return self.length

    @property
    def is_unused(self) -> bool:
        return not (self.attributes or self.keys or self.items or self.operations or self.literals or self.types)


def uses_of(function: types.FunctionType) -> dict[str, Use]:
    """The use of each parameter of a function; empty when its source can't be read."""
    return _uses(function, MAX_CALLS_DEEP)


@functools.lru_cache(maxsize=20_000)
def _uses(function: types.FunctionType, deeper: int) -> dict[str, Use]:
    node = definition_of(function)
    if node is None:
        return {}
    reader = _Reader(function, deeper)
    arguments = node.args
    parameters = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]
    reader.names = {parameter.arg: Use() for parameter in parameters}
    uses = dict(reader.names)
    for statement in node.body:
        reader.visit(statement)
    if node.name == "__init__" and parameters:
        reader.follow_attributes(parameters[0].arg)
    return uses


def definition_of(function: types.FunctionType) -> FunctionNode | None:
    """The def statement a function was made by."""
    return _definitions(function.__code__.co_filename).get((function.__name__, function.__code__.co_firstlineno))


@functools.lru_cache(maxsize=2_000)
def _definitions(path: str) -> dict[tuple[str, int], FunctionNode]:
    try:
        tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return {}
    return {
        (node.name, min([node.lineno, *(item.lineno for item in node.decorator_list)])): node
        for node in ast.walk(tree)
        if isinstance(node, FunctionNode)
    }


class _Reader(ast.NodeVisitor):
    """Walks one function, keeping which names hold which value."""

    def __init__(self, function: types.FunctionType, deeper: int) -> None:
        self.function = function
        self.deeper = deeper
        self.names: dict[str, Use] = {}

    def follow_attributes(self, own: str) -> None:
        """Read every other method of the class for what it does with self.x, where a constructor keeps a value."""
        kept = self.names.get(own)
        owner = _class_of(self.function)
        if kept is None or owner is None or not kept.attributes:
            return
        for method in list(vars(owner).values()):
            if not isinstance(method, types.FunctionType) or method.__name__ == "__init__":
                continue
            node = definition_of(method)
            if node is None or not node.args.args:
                continue
            reader = _Reader(method, self.deeper)
            reader.names = {node.args.args[0].arg: kept}
            for statement in node.body:
                reader.visit(statement)

    def value(self, node: ast.expr) -> Use | None:
        """The use an expression stands for, or None when it is not a value being followed."""
        match node:
            case ast.Name(id=name):
                return self.names.get(name)
            case ast.Attribute(value=base, attr=name):
                held = self.value(base)
                return held.attribute(name) if held is not None else None
            case ast.Subscript(value=base, slice=ast.Constant(value=str(key))):
                held = self.value(base)
                return held.key(key) if held is not None else None
            case ast.Subscript(value=base, slice=index):
                held = self.value(base)
                if held is None:
                    return None
                if isinstance(index, ast.Slice):
                    held.operations["x[:1]"] = lambda x: x[:1]
                    return held
                return held.item()
            case ast.Call(func=ast.Attribute(value=base, attr="get" | "pop"), args=[ast.Constant(value=str(key)), *_]):
                held = self.value(base)
                return held.key(key) if held is not None else None
            case ast.BoolOp(values=[first, *_]) | ast.IfExp(body=first) | ast.NamedExpr(value=first):
                return self.value(first)
            case ast.Call(func=ast.Name(id="len"), args=[inner]) if "len" not in self.names:
                held = self.value(inner)
                return held.size() if held is not None else None
            case ast.Call(func=ast.Name(id=name), args=[inner, *_]) if name in _CONVERTS and name not in self.names:
                held = self.value(inner)
                return held.outcome() if held is not None else None
            case ast.Call(func=ast.Attribute(value=base)):
                held = self.value(base)
                return held.outcome() if held is not None else None
            case ast.Await(value=inner):
                held = self.value(inner)
                if held is not None:
                    held.operations["await x"] = lambda x: x.__await__
        return None

    def bind(self, target: ast.expr, use: Use | None) -> None:
        if use is None:
            if isinstance(target, ast.Name):
                self.names.pop(target.id, None)
            return
        if isinstance(target, ast.Name):
            self.names[target.id] = use
        elif isinstance(target, ast.Attribute):
            holder = self.value(target.value)
            if holder is not None:
                holder.attributes[target.attr] = use
        elif isinstance(target, ast.Tuple | ast.List):
            for part in target.elts:
                self.bind(part, use.item())

    def visit_Assign(self, node: ast.Assign) -> None:
        self.visit(node.value)
        for target in node.targets:
            self.bind(target, self.value(node.value))

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if node.value is not None:
            self.visit(node.value)
            self.bind(node.target, self.value(node.value))

    def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
        self.visit(node.value)
        self.bind(node.target, self.value(node.value))

    def visit_For(self, node: ast.For | ast.AsyncFor) -> None:
        self._loop(node.target, node.iter)
        for statement in [*node.body, *node.orelse]:
            self.visit(statement)

    visit_AsyncFor = visit_For

    def visit_comprehension(self, node: ast.comprehension) -> None:
        self._loop(node.target, node.iter)
        for condition in node.ifs:
            self.visit(condition)

    def _comprehension(self, node: ast.ListComp | ast.SetComp | ast.GeneratorExp | ast.DictComp) -> None:
        # The generators bind the names the element uses, though they come after it.
        for generator in node.generators:
            self.visit(generator)
        for part in (node.key, node.value) if isinstance(node, ast.DictComp) else (node.elt,):
            self.visit(part)

    visit_ListComp = visit_SetComp = visit_GeneratorExp = visit_DictComp = _comprehension

    def _loop(self, target: ast.expr, source: ast.expr) -> None:
        self.visit(source)
        match source, target:
            case ast.Call(func=ast.Name(id="enumerate"), args=[inner, *_]), ast.Tuple(elts=[_, second]):
                self._loop(second, inner)
                return
            case ast.Call(
                func=ast.Name(id="sorted" | "reversed" | "list" | "set" | "tuple" | "iter"), args=[inner, *_]
            ), _:
                self._loop(target, inner)
                return
            case ast.Call(func=ast.Attribute(value=base, attr="items" | "values"), args=[]), _:
                held = self.value(base)
                part = target.elts[1] if isinstance(target, ast.Tuple) and len(target.elts) == 2 else target
                if held is not None:
                    self.bind(part, held.item())
                    return
        use = self.value(source)
        if use is not None:
            use.operations["iter(x)"] = iter
            self.bind(target, use.item())
        else:
            self.bind(target, None)

    def visit_Compare(self, node: ast.Compare) -> None:
        sides = [node.left, *node.comparators]
        for left, comparison, right in zip(sides, node.ops, sides[1:], strict=False):
            for one, other in ((left, right), (right, left)):
                use = self.value(one)
                if use is None or not isinstance(comparison, _COMPARED):
                    continue
                if isinstance(comparison, ast.In | ast.NotIn) and one is right:
                    if isinstance(left, ast.Constant):
                        if isinstance(left.value, str):
                            use.literals.append(f"a{left.value}b")
                        use.operations[f"{left.value!r} in x"] = partial(_flipped, operator.contains, left.value)
                    continue
                constants = self._constants(other)
                use.literals += constants
                if constants and isinstance(comparison, ast.Lt | ast.LtE | ast.Gt | ast.GtE):
                    # Either side of a bound, whichever way it is written.
                    whole = [value for value in constants if type(value) is int]
                    use.literals += [near for value in whole for near in (value - 1, value + 1)]
                    use.operations[f"x < {constants[0]!r}"] = partial(_flipped, operator.lt, constants[0])
        self.generic_visit(node)

    def visit_BinOp(self, node: ast.BinOp) -> None:
        apply = _ARITHMETIC.get(type(node.op))
        for value, other, is_left in ((node.left, node.right, True), (node.right, node.left, False)):
            use, constants = self.value(value), self._constants(other)
            # "%s" % x takes anything, and says nothing of x.
            is_format = isinstance(node.op, ast.Mod) and not is_left and constants and isinstance(constants[0], str)
            if use is None or apply is None or not constants or is_format:
                continue
            constant, name = constants[0], type(node.op).__name__
            if is_left:
                use.operations[f"x {name} {constant!r}"] = partial(_flipped, apply, constant)
            else:
                use.operations[f"{constant!r} {name} x"] = partial(apply, constant)
        self.generic_visit(node)

    def visit_UnaryOp(self, node: ast.UnaryOp) -> None:
        use = self.value(node.operand)
        if use is not None and isinstance(node.op, ast.USub):
            use.operations["-x"] = operator.neg
        self.generic_visit(node)

    def visit_With(self, node: ast.With | ast.AsyncWith) -> None:
        for item in node.items:
            use = self.value(item.context_expr)
            if use is not None:
                use.attribute("__enter__" if isinstance(node, ast.With) else "__aenter__")
        self.generic_visit(node)

    visit_AsyncWith = visit_With

    def visit_Match(self, node: ast.Match) -> None:
        use = self.value(node.subject)
        if use is not None:
            for case in node.cases:
                for part in ast.walk(case.pattern):
                    if isinstance(part, ast.MatchValue):
                        use.literals += self._constants(part.value)
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        self.value(node)
        self.generic_visit(node)

    def visit_Subscript(self, node: ast.Subscript) -> None:
        self.value(node)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        self.value(node)
        called = self.value(node.func)
        if called is not None and isinstance(node.func, ast.Name | ast.Subscript):
            called.operations["x()"] = _called
        if isinstance(node.func, ast.Attribute):
            self._text(node.func, node.args)
        self._pass_on(node)
        self.generic_visit(node)

    def _text(self, method: ast.Attribute, arguments: list[ast.expr]) -> None:
        """Learn what text a string method or a regular expression looks for."""
        use = self.value(method.value)
        shape = _LOOKS_FOR.get(method.attr)
        if use is not None and shape and arguments:
            use.literals += [shape.format(value) for value in self._constants(arguments[0]) if isinstance(value, str)]
        if method.attr not in _MATCHES:
            return
        holder = self._object(method.value)
        if isinstance(holder, re.Pattern) and arguments:
            pattern, text = holder.pattern, arguments[0]
        elif holder is re and len(arguments) > 1:
            pattern, text = next(iter(self._constants(arguments[0])), None), arguments[1]
        else:
            return
        searched = self.value(text)
        if searched is not None and isinstance(pattern, str):
            searched.literals += examples(pattern)

    def _pass_on(self, node: ast.Call) -> None:
        """Learn from the function a value is passed to."""
        passed = [(index, self.value(argument)) for index, argument in enumerate(node.args)]
        named = [(keyword.arg, self.value(keyword.value)) for keyword in node.keywords if keyword.arg]
        followed = [(place, use) for place, use in [*passed, *named] if use is not None]
        if not followed:
            return
        target = self._object(node.func)
        if target is isinstance and len(node.args) == 2 and passed[0][1] is not None:
            passed[0][1].types += self._classes(node.args[1])
            return
        if isinstance(target, types.BuiltinFunctionType | type) and target.__module__ == "builtins":
            first = passed[0][1] if passed else None
            if first is not None and target is open:
                first.types.append(str)
            elif first is not None and len(node.args) == 1 and target.__name__ in _SAYS_SOMETHING:
                first.operations[f"{target.__name__}(x)"] = target
            return
        function = _python_function(target)
        for place, use in followed:
            if function is None or self.deeper == 0:
                use.escapes = True
            else:
                self._merge_parameter(function, target, place, use)

    def _merge_parameter(self, function: types.FunctionType, target: object, place: int | str, use: Use) -> None:
        names = list(inspect.signature(function).parameters)
        if isinstance(target, type):
            names = names[1:]
        name = place if isinstance(place, str) else names[place] if place < len(names) else ""
        annotation = getattr(function, "__annotations__", {}).get(name)
        if annotation is not None:
            use.types.append(Annotated(function, name))
        elif found := _uses(function, self.deeper - 1).get(name):
            merge(use, found)
        else:
            use.escapes = True

    def _object(self, node: ast.expr) -> object:
        """What a name or a dotted name stands for where the function was written."""
        if isinstance(node, ast.Name) and node.id not in self.names:
            space = self.function.__globals__
            builtin = space.get("__builtins__")
            builtin = vars(builtin) if isinstance(builtin, types.ModuleType) else builtin or {}
            return space.get(node.id, builtin.get(node.id))
        if isinstance(node, ast.Attribute):
            holder = self._object(node.value)
            if isinstance(holder, types.ModuleType | type):
                return inspect.getattr_static(holder, node.attr, None)
        return None

    def _classes(self, node: ast.expr) -> list[object]:
        parts = node.elts if isinstance(node, ast.Tuple) else [node]
        found: list[object] = []
        for part in parts:
            value = self._object(part)
            found += value if isinstance(value, tuple) else [value]
        return [value for value in found if isinstance(value, type)]

    def _constants(self, node: ast.expr) -> list[object]:
        """The constants an expression is: written out, or by the name of a constant or enum member."""
        if isinstance(node, ast.Constant):
            return [node.value]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant):
            return [-node.operand.value] if isinstance(node.operand.value, int | float) else []
        if isinstance(node, ast.Tuple | ast.List | ast.Set):
            return [value for part in node.elts for value in self._constants(part)]
        value = self._object(node)
        if isinstance(value, tuple | list | set | frozenset | dict):
            return [item for item in list(value)[:8] if isinstance(item, str | int | float | bytes)]
        return [value] if isinstance(value, str | int | float | bytes) else []


# Built-in functions that take only some values, and do nothing but look at them.
_SAYS_SOMETHING = frozenset(
    {
        *("abs", "chr", "float", "hex", "int", "max", "min", "ord", "range", "round", "sum"),
        *("all", "any", "bytes", "dict", "enumerate", "frozenset", "iter", "len", "list", "next", "reversed"),
        *("set", "sorted", "tuple"),
    }
)
# Text in which each string method finds what it is given.
_FOUND_INSIDE = ("split", "rsplit", "partition", "rpartition", "find", "rfind", "index", "count", "replace")
_LOOKS_FOR = {"startswith": "{}a", "endswith": "a{}", "removeprefix": "{}a", "removesuffix": "a{}"}
_LOOKS_FOR |= dict.fromkeys(_FOUND_INSIDE, "a{}b")
_MATCHES = frozenset({"match", "fullmatch", "search", "findall", "finditer", "sub", "split"})
# Built-in functions whose answer is the value itself in another form.
_CONVERTS = frozenset({"str", "int", "float", "bytes", "abs", "ord", "list", "tuple", "set", "sorted", "dict"})
_ARITHMETIC: dict[type[ast.operator], Callable[[Any, Any], object]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}


def _flipped(apply: Callable[[Any, Any], object], second: object, first: object) -> object:
    return apply(first, second)


def _called(value: object) -> object:
    if not callable(value):
        raise TypeError("not callable")
    return value


@dataclass(frozen=True)
class Annotated:
    """The hint of another function's parameter, read only when it is needed."""

    function: types.FunctionType
    name: str


def merge(into: Use, other: Use, seen: frozenset[int] = frozenset()) -> None:
    """Add to one use everything another says."""
    if into is other or id(other) in seen:
        return
    seen |= {id(other)}
    into.operations |= other.operations
    into.literals += [value for value in other.literals if value not in into.literals]
    into.types += [value for value in other.types if value not in into.types]
    into.escapes |= other.escapes
    into.required |= other.required
    into.rejected |= other.rejected
    for name, use in list(other.attributes.items()):
        merge(into.attribute(name), use, seen)
    for name, use in list(other.keys.items()):
        merge(into.key(name), use, seen)
    if other.items is not None:
        merge(into.item(), other.items, seen)
    if other.computed is not None:
        merge(into.outcome(), other.computed, seen)
    if other.length is not None:
        merge(into.size(), other.length, seen)


def _python_function(target: object) -> types.FunctionType | None:
    if isinstance(target, type):
        target = target.__init__  # type: ignore[misc]
    if isinstance(target, staticmethod | classmethod):
        target = target.__func__
    target = inspect.unwrap(target) if callable(target) else target
    return target if isinstance(target, types.FunctionType) else None


def _class_of(function: types.FunctionType) -> type | None:
    """The class a method was written in."""
    owner: object = sys.modules.get(function.__module__)
    for name in function.__qualname__.split(".")[:-1]:
        owner = getattr(owner, name, None)
    return owner if isinstance(owner, type) else None


def attribute_names(cls: type) -> Iterator[str]:
    """Every attribute an object of the class may have: the class's, and the ones its methods set."""
    yield from dir(cls)
    for base in cls.__mro__:
        # The built-in class type holds a descriptor there, which says nothing of its own.
        annotations = vars(base).get("__annotations__")
        yield from annotations if isinstance(annotations, dict) else ()
        for method in list(vars(base).values()):
            if isinstance(method, types.FunctionType):
                yield from (item.argval for item in dis.get_instructions(method) if item.opname == "STORE_ATTR")

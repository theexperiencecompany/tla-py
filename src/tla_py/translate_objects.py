"""Translate classes: attribute reads and writes, method calls, construction, isinstance and identity.

Mixed into the translator, whose statement and expression machinery it uses. See objects.py
for the heap these operate on.
"""

import ast
import dataclasses
import datetime
import enum
import inspect
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from tla_py.binding import Binding, BindingError, bind
from tla_py.effects import BUILTIN_MUTATORS
from tla_py.encode import to_tla
from tla_py.errors import TranslationError
from tla_py.objects import HEAP_FIELD, OBJECT_EQ, OBJECT_INIT, ClassInfo, Method, MethodKind, case_arms, method_operator

if TYPE_CHECKING:
    from tla_py.translate import _Function, _Translator

FACTORY_SENTINEL = "__tlapy_factory__"
FACTORIES = (list, dict, set, frozenset, tuple)
# isinstance(x, T) for a builtin T: the tags whose values are instances of T.
BUILTIN_TAGS: dict[type, str] = {
    bool: '{"bool"}',
    int: '{"int", "bool"}',
    str: '{"str"}',
    bytes: '{"bytes"}',
    list: '{"list"}',
    tuple: '{"tuple"}',
    dict: '{"dict"}',
    set: '{"set"}',
    frozenset: '{"frozenset"}',
    type(None): '{"none"}',
    float: '{"float"}',
    datetime.datetime: '{"datetime"}',
    # PyRuntime has no plain dates, so every date a model holds is a datetime.
    datetime.date: '{"datetime"}',
    datetime.timedelta: '{"timedelta"}',
    datetime.timezone: '{"tz"}',
    datetime.tzinfo: '{"tz"}',
}


@dataclass(frozen=True)
class AttributeRoot:
    """The object attribute a changed container lives in: base.attr[k1]...[kn]."""

    base: ast.expr
    attr: str


class ObjectTranslation:
    """Translator methods for objects; self is the _Translator."""

    # --------------------------------------------------------------- reading

    def _attribute(
        self: "_Translator", node: ast.Attribute, function: "_Function", env: str, renames: dict[str, str]
    ) -> str:
        static = self._static_attribute(node, function)
        if static is not None:
            return static
        properties = {
            name: method
            for name, method in self.classes.methods_named(node.attr).items()
            if method.kind is MethodKind.PROPERTY
        }
        if properties and all(method.node is None for method in properties.values()):
            self.run_time_stops.append(
                f"the library property .{node.attr} of {', '.join(sorted(properties))} is not translated, so reading "
                f"it stops the check (line {node.lineno})"
            )
        heap = self._heap(env)
        receiver = self._expr(node.value, function, env, renames)
        if not (self.classes.is_used or self.classes.enums):
            # No objects in the model: the value is a built-in one, whose attributes GetField reads.
            return self._strict([receiver], lambda values: f'GetField({values[0]}, "{node.attr}")')
        if not properties:
            return self._strict([receiver], lambda values: f'GetAttr({heap}, {values[0]}, "{node.attr}")')

        def read(values: list[str]) -> str:
            value = values[0]
            arms = [
                f'{value}.cls = "{owner}" -> {self._pure_call(method, [value], env, node)}'
                for owner, method in properties.items()
            ]
            fallback = f'GetAttr({heap}, {value}, "{node.attr}")'
            return f'(IF {value}.t = "ref" THEN CASE {" [] ".join(arms)} [] OTHER -> {fallback} ELSE {fallback})'

        return self._strict([receiver], read)

    def _static_attribute(self: "_Translator", node: ast.Attribute, function: "_Function") -> str | None:
        """Color.RED, a class's data attribute Config.LIMIT, or settings.limit of a module object nothing
        in the module changes: values known when translating."""
        if not isinstance(node.value, ast.Name) or not hasattr(self.model.module, node.value.id):
            return None
        name = node.value.id
        if name in self.state or name in function.locals:
            return None
        owner = getattr(self.model.module, name)
        if not isinstance(owner, type):
            if name not in self.constant_objects:
                return None
            if not hasattr(owner, node.attr):
                raise TranslationError(f"tla-py can't translate {ast.unparse(node)} (line {node.lineno})")
            value = getattr(owner, node.attr)
            if callable(value):
                raise TranslationError(f"tla-py can't translate {ast.unparse(node)} as a value (line {node.lineno})")
            return to_tla(value)
        if issubclass(owner, enum.Enum):
            if node.attr not in owner.__members__:
                raise TranslationError(f"tla-py can't translate {ast.unparse(node)} (line {node.lineno})")
            return to_tla(owner[node.attr])
        value = inspect.getattr_static(owner, node.attr, None)
        if value is None or callable(value) or isinstance(value, property | staticmethod | classmethod):
            raise TranslationError(f"tla-py can't translate {ast.unparse(node)} as a value (line {node.lineno})")
        return to_tla(value)

    def _heap(self: "_Translator", env: str) -> str:
        return f"{env}.{HEAP_FIELD}" if self.has_heap else "<<>>"

    # ------------------------------------------------------------ comparing

    def _equality(self: "_Translator", is_equal: bool, left: str, right: str, env: str, line: int = 0) -> str:
        if not self.classes.is_used:
            return f"{'PyEq' if is_equal else 'PyNe'}({left}, {right})"
        plain = f"{'PyEqH' if is_equal else 'PyNeH'}({self._heap(env)}, {left}, {right})"
        if not (self.has_hook("__eq__") or self.has_hook("__ne__")):
            return plain
        return self._rich_equality(is_equal, left, right, env, plain, line)

    def _rich_equality(
        self: "_Translator", is_equal: bool, left: str, right: str, env: str, plain: str, line: int
    ) -> str:
        """== and != when a class defines __eq__ or __ne__: Python's order, the left operand's method, then the
        right's reflected, then identity. A right operand of a subclass, which Python asks first, is a gap."""

        def side(a: str, b: str) -> str:
            eq = self._hooked("__eq__", a, "PyNotImplemented", lambda: self._hook("__eq__", a, [b], env, line))
            if is_equal:
                return eq
            ne_from_eq = self._hooked(
                "__eq__", a, "PyNotImplemented", lambda: f"HookNe({self._hook('__eq__', a, [b], env, line)})"
            )
            return self._hooked("__ne__", a, ne_from_eq, lambda: self._hook("__ne__", a, [b], env, line))

        first, second = self._fresh("eq"), self._fresh("eq")
        same = f'({left}.t = "ref" /\\ {right}.t = "ref" /\\ {left}.id = {right}.id)'
        fallback = f"PyBool({same})" if is_equal else f"PyBool(~{same})"
        rich = (
            f'(LET {first} == {side(left, right)} IN IF IsExc({first}) \\/ {first}.t # "notimpl" THEN {first} '
            f"ELSE LET {second} == {side(right, left)} IN "
            f'IF IsExc({second}) \\/ {second}.t # "notimpl" THEN {second} ELSE {fallback})'
        )
        pairs = [
            f'<<"{sub.name}", "{sup.name}">>'
            for sub in self.classes.by_name.values()
            for sup in self.classes.by_name.values()
            if sub is not sup and issubclass(sub.cls, sup.cls) and sub.hooks & {"__eq__", "__ne__"}
        ]
        if pairs:
            gap = 'Gap("== with a right operand of a subclass that defines __eq__, which Python asks first")'
            subclass = f"<<{right}.cls, {left}.cls>> \\in {{{', '.join(pairs)}}}"
            rich = f'IF {left}.t = "ref" /\\ {right}.t = "ref" /\\ {subclass} THEN {gap} ELSE {rich}'
        custom = " \\/ ".join(
            f'({value}.t = "ref" /\\ {value}.hk \\cap {{"eq", "ne"}} # {{}})' for value in (left, right)
        )
        return f"(IF {custom} THEN {rich} ELSE {plain})"

    def _identity(self, left: ast.expr, left_name: str, right: ast.expr, right_name: str) -> str:
        """x is y as a TLA+ boolean: objects by id, Enum members by member, None/True/False by value."""
        for side, other in ((right, left_name), (left, right_name)):
            if isinstance(side, ast.Name) and side.id == FACTORY_SENTINEL:
                return f'{other}.t = "factory"'
        return (
            f'IF {left_name}.t = {right_name}.t /\\ {left_name}.t \\in {{"ref", "cref"}} '
            f"THEN {left_name}.id = {right_name}.id "
            f"ELSE IF {left_name}.t # {right_name}.t THEN FALSE "
            f'ELSE IF {left_name}.t \\in {{"none", "bool", "enum", "type", "notimpl"}} THEN {left_name} = {right_name} '
            f'ELSE Assert(FALSE, "tla-py-gap: is between two {left_name}.t values")'
        )

    def _isinstance(
        self: "_Translator", node: ast.Call, function: "_Function", env: str, renames: dict[str, str]
    ) -> str:
        if len(node.args) != 2 or node.keywords:
            raise TranslationError(f"tla-py translates isinstance(x, T) with two arguments (line {node.lineno})")
        kinds = node.args[1].elts if isinstance(node.args[1], ast.Tuple) else [node.args[1]]
        types = [self._class_named(kind) for kind in kinds]

        def test(values: list[str]) -> str:
            value = values[0]
            tests = []
            for kind in types:
                if kind is object:
                    tests.append("TRUE")
                elif kind in BUILTIN_TAGS:
                    tests.append(f"{value}.t \\in {BUILTIN_TAGS[kind]}")
                    if kind in (str, int):
                        tests.append(f'({value}.t = "enum" /\\ {value}.b.t \\in {BUILTIN_TAGS[kind]})')
                elif issubclass(kind, enum.Enum):
                    tests.append(f'({value}.t = "enum" /\\ {value}.cls = "{kind.__name__}")')
                else:
                    names = [info.name for info in self.classes.by_name.values() if issubclass(info.cls, kind)]
                    listed = ", ".join(f'"{name}"' for name in names)
                    tests.append(f'({value}.t = "ref" /\\ {value}.cls \\in {{{listed}}})')
            return f"PyBool({' \\/ '.join(tests)})"

        tested = self._expr(node.args[0], function, env, renames, raw=True)
        return self._strict([self._shallow(tested, env)], test)

    def _class_named(self: "_Translator", node: ast.expr) -> type:
        if (isinstance(node, ast.Constant) and node.value is None) or _is_none_type(node):
            return type(None)
        value = self._module_object(node)
        if value is object:
            return object
        if not isinstance(value, type) or (value not in BUILTIN_TAGS and value.__module__ == "builtins"):
            raise TranslationError(f"tla-py can't translate isinstance against {ast.unparse(node)}")
        return value

    # --------------------------------------------------------------- methods

    def is_user_method_call(self: "_Translator", call: ast.Call) -> bool:
        return isinstance(call.func, ast.Attribute) and (
            _is_super(call.func.value) or bool(self.classes.methods_named(call.func.attr))
        )

    def _method_candidates(
        self: "_Translator", call: ast.Call, function: "_Function"
    ) -> tuple[ast.expr, dict[str, Method]]:
        """The receiver a method call evaluates, and the method each receiver class runs.

        For super().m(...), the receiver is the method's own first parameter, and each class that may be
        the receiver's runs the m that comes after the method's class in that class's MRO.
        """
        attr = call.func.attr  # type: ignore[attr-defined]
        if not _is_super(call.func.value):  # type: ignore[attr-defined]
            return call.func.value, self.classes.methods_named(attr)  # type: ignore[attr-defined]
        owner = self.classes.owner_of(function.name)
        node = function.node
        if owner is None or not node.args.args or call.func.value.args or call.func.value.keywords:  # type: ignore[attr-defined]
            raise TranslationError(
                f"tla-py translates super() only with no arguments, in a method (line {call.lineno})"
            )
        candidates = {}
        for info in self.classes.by_name.values():
            if issubclass(info.cls, owner.cls):
                candidates[info.name] = self.classes.resolve_after(info, owner.cls, attr, call.lineno)
        if OBJECT_INIT in candidates.values() and (call.args or call.keywords):
            raise TranslationError(
                f"super().__init__(...) reaches object, which takes no arguments (line {call.lineno})"
            )
        receiver = ast.copy_location(ast.Name(id=node.args.args[0].arg, ctx=ast.Load()), call.func.value)  # type: ignore[attr-defined]
        return receiver, candidates

    def _method_arguments(
        self: "_Translator", call: ast.Call, method: Method
    ) -> tuple[Binding, Callable[[list[str]], list[str]]]:
        info = self.classes.check(method.owner)
        definition = vars(info.cls).get(method.node.name) if method.node else None
        if isinstance(definition, staticmethod):
            definition = definition.__func__
        if isinstance(definition, property):
            definition = definition.fget
        if definition is None:
            raise TranslationError(f"tla-py can't find the method {method.owner}.{call.func.attr}")  # type: ignore[attr-defined]
        try:
            binding = bind(
                call, f"{method.owner}.{method.node.name}",  # type: ignore[union-attr]
                inspect.signature(definition), skip=0 if method.kind is MethodKind.STATIC else 1,
            )  # fmt: skip
        except BindingError as error:
            raise TranslationError(str(error)) from error
        return binding, self._assembler(binding)

    def _dispatch(
        self: "_Translator",
        call: ast.Call,
        receiver: str,
        values: list[str],
        env: str,
        candidates: dict[str, Method],
        invoke: Callable[[Method, list[str]], str],
    ) -> str:
        """CASE over the receiver's class: each class's own method, AttributeError for the rest."""
        if candidates and all(
            method.node is None and method not in (OBJECT_INIT, OBJECT_EQ) for method in candidates.values()
        ):
            owners = ", ".join(sorted(candidates))
            self.run_time_stops.append(
                f"the library method .{call.func.attr} of {owners} is not translated, so the call stops the check "  # type: ignore[attr-defined]
                f"when it runs (line {call.lineno})"
            )
        arms = []
        for owner, method in candidates.items():
            if method is OBJECT_INIT:
                # super().__init__() reaching object: nothing runs.
                arms.append(f'{receiver}.cls = "{owner}" -> [{env} EXCEPT !.ctl = "normal", !.ret = PyNone]')
                continue
            if method is OBJECT_EQ:
                other = values[0]
                same = f'{other}.t = "ref" /\\ {other}.id = {receiver}.id'
                answer = f"IF {same} THEN PyBool(TRUE) ELSE PyNotImplemented"
                arms.append(f'{receiver}.cls = "{owner}" -> [{env} EXCEPT !.ctl = "normal", !.ret = {answer}]')
                continue
            if method.node is None:
                arms.append(f'{receiver}.cls = "{owner}" -> Raise({env}, Gap("the library method .{call.func.attr}"))')  # type: ignore[attr-defined]
                continue
            _binding, assemble = self._method_arguments(call, method)
            arguments = assemble(values) if method.kind is MethodKind.STATIC else [receiver, *assemble(values)]
            arms.append(f'{receiver}.cls = "{owner}" -> {invoke(method, arguments)}')
        missing = (
            f'Raise({env}, Err("AttributeError", "\'" \\o TypeName({receiver}) \\o "\' object has no attribute '
            f"'{call.func.attr}'\"))"  # type: ignore[attr-defined]
        )
        not_object = f'Raise({env}, Gap("calling .{call.func.attr} on a " \\o TypeName({receiver})))'  # type: ignore[attr-defined]
        return f'IF {receiver}.t # "ref" THEN {not_object} ELSE CASE {" [] ".join([*arms, f"OTHER -> {missing}"])}'

    def has_hook(self: "_Translator", hook: str) -> bool:
        """Does some class the model may hold objects of have this special method?"""
        return any(hook in info.hooks for info in self.classes.by_name.values())

    def _hook(self: "_Translator", hook: str, receiver: str, arguments: list[str], env: str, line: int) -> str:
        """receiver.<hook>(*arguments) for an object whose class has the special method: its value or exception.

        The call runs the class's translated method; a class whose method tla-py can't translate, or one written
        by dataclasses or Pydantic, stops the check there. A special method that changes state is refused, as
        the operations that run one are expressions.
        """
        gap = (
            f'[{env} EXCEPT !.ctl = "raise", !.exc = Gap("the special method " \\o TypeName({receiver}) \\o ".{hook}")]'
        )
        arms = []
        for info in self.classes.by_name.values():
            method = info.methods.get(hook)
            if hook not in info.hooks:
                continue
            if method is None or method.node is None:
                arms.append(f'{receiver}.cls = "{info.name}" -> {gap}')
                continue
            if method.node.name in self.effects.methods:
                raise TranslationError(
                    f"{info.cls.__qualname__}.{hook} changes state, which tla-py doesn't translate (line {line})"
                )
            parameters = [argument.arg for argument in method.node.args.args]
            if len(parameters) != len(arguments) + 1 or method.node.args.vararg or method.node.args.kwonlyargs:
                raise TranslationError(f"tla-py translates {info.cls.__qualname__}.{hook} with its plain parameters")
            arms.append(f'{receiver}.cls = "{info.name}" -> {self._invoke(method, [receiver, *arguments], env)}')
        result = self._fresh("hk")
        body = case_arms([*arms, f"OTHER -> {gap}"])
        return (
            f'(LET {result} == {body} IN IF {result}.ctl = "raise" THEN {result}.exc '
            f"ELSE {self._returned(result, env, raw=False)})"
        )

    def _truth(self: "_Translator", value: str, env: str, line: int) -> str:
        """bool(value): an object's __bool__, else its __len__, else Python's truth for the value."""
        size = self._fresh("n")
        by_len = self._hooked(
            "__len__", value, f"PyBool(Truthy({value}))",
            lambda: (
                f"(LET {size} == HookLen({self._hook('__len__', value, [], env, line)}) IN "
                f"IF IsExc({size}) THEN {size} ELSE PyBool({size}.v # 0))"
            ),
        )  # fmt: skip
        return self._hooked(
            "__bool__", value, by_len, lambda: f"HookBool({self._hook('__bool__', value, [], env, line)})"
        )

    def _text_or_type(self: "_Translator", target: type, value: str, env: str, line: int) -> str:
        """type(value), str(value) or repr(value), running an object's __str__ or __repr__."""
        if target is type:
            return f"PyTypeOf({value})"
        as_repr = self._hooked(
            "__repr__", value, f"ReprOf({value})",
            lambda: f'HookText({self._hook("__repr__", value, [], env, line)}, "__repr__")',
        )  # fmt: skip
        if target is repr:
            return as_repr
        plain = self._hooked(
            "__repr__", value, f"StrOf({value})",
            lambda: f'HookText({self._hook("__repr__", value, [], env, line)}, "__repr__")',
        )  # fmt: skip
        return self._hooked(
            "__str__", value, plain, lambda: f'HookText({self._hook("__str__", value, [], env, line)}, "__str__")'
        )

    def _hooked(self: "_Translator", hook: str, value: str, plain: str, run: Callable[[], str]) -> str:
        """plain, or run() when value is an object whose class has the special method hook."""
        if not self.has_hook(hook):
            return plain
        short = hook.strip("_")
        return f'(IF {value}.t = "ref" /\\ "{short}" \\in {value}.hk THEN {run()} ELSE {plain})'

    def _argument_expressions(
        self: "_Translator", call: ast.Call, candidates: dict[str, Method], function: "_Function", env: str,
        renames: dict[str, str],
    ) -> list[str]:  # fmt: skip
        """The call's arguments in evaluation order, the same for every class it may dispatch to."""
        translatable = [method for method in candidates.values() if method.node is not None]
        if not translatable:
            return [
                self._expr(argument, function, env, renames, raw=True)
                for argument in [*call.args, *(k.value for k in call.keywords)]
            ]
        binding, _assemble = self._method_arguments(call, translatable[0])
        return [self._expr(argument, function, env, renames, raw=True) for argument in binding.arguments]

    def _method_effect(
        self: "_Translator",
        call: ast.Call,
        function: "_Function",
        env: str,
        renames: dict[str, str],
        then: Callable[[str, str], str],
    ) -> str:
        receiver_node, candidates = self._method_candidates(call, function)
        receiver = self._expr(receiver_node, function, env, renames)
        arguments = self._argument_expressions(call, candidates, function, env, renames)

        def run(evaluated: list[str]) -> str:
            recv, values = evaluated[0], evaluated[1:]
            result = self._fresh("r")
            back = self._fresh("e")
            body = self._dispatch(
                call, recv, values, env, candidates, lambda method, args: self._invoke(method, args, env)
            )
            return (
                f"(LET {result} == {body} IN LET {back} == {self._copy_back(env, result)} IN "
                f'IF {result}.ctl = "raise" THEN Raise({back}, {result}.exc) ELSE {then(back, f"{result}.ret")})'
            )

        return self._with_values([receiver, *arguments], env, run)

    def _pure_method(
        self: "_Translator",
        call: ast.Call,
        function: "_Function",
        env: str,
        renames: dict[str, str],
        *,
        raw: bool = False,
    ) -> str:
        receiver_node, candidates = self._method_candidates(call, function)
        receiver = self._expr(receiver_node, function, env, renames)
        arguments = self._argument_expressions(call, candidates, function, env, renames)

        def run(evaluated: list[str]) -> str:
            recv, values = evaluated[0], evaluated[1:]
            result = self._fresh("r")
            body = self._dispatch(
                call, recv, values, env, candidates, lambda method, args: self._invoke(method, args, env)
            )
            return (
                f'(LET {result} == {body} IN IF {result}.ctl = "raise" THEN {result}.exc '
                f"ELSE {self._returned(result, env, raw=raw)})"
            )

        return self._strict([receiver, *arguments], run)

    def _pure_call(self: "_Translator", method: Method, arguments: list[str], env: str, node: ast.AST) -> str:
        if method.node is None:
            return f'Gap("the library property .{getattr(node, "attr", "")}")'
        if method.node.name in self.effects.methods:
            raise TranslationError(
                f"the property {method.owner}.{method.node.name} changes state, which tla-py doesn't translate"
            )
        result = self._fresh("r")
        return (
            f"(LET {result} == {self._invoke(method, arguments, env)} IN "
            f'IF {result}.ctl = "raise" THEN {result}.exc ELSE {self._returned(result, env, raw=True)})'
        )

    def _invoke(self: "_Translator", method: Method, arguments: list[str], env: str) -> str:
        operator = method.operator
        self._require_method(operator)
        return self._entered(operator, arguments, env)

    def _copy_back(self: "_Translator", env: str, result: str) -> str:
        if not self.state:
            return env
        return f"[{env} EXCEPT {', '.join(f'!.g_{name} = {result}.g_{name}' for name in self.state)}]"

    # ---------------------------------------------------------- constructing

    def is_isolated_effect(self: "_Translator", call: ast.Call, receiver: ast.expr) -> bool:
        """True when a call can't change which list, dict or set the receiver expression names."""
        if isinstance(receiver, ast.Name) and receiver.id not in self.model.state_names:
            # A call can't rebind a local, and a local changed in place is a fresh value no call can reach.
            return True
        if isinstance(call.func, ast.Name) and call.func.id in self.function_nodes:
            # A function that writes no name the receiver reads, and changes no object, leaves the receiver be.
            writes = self.model.writes.get(call.func.id, frozenset())
            names = {node.id for node in ast.walk(receiver) if isinstance(node, ast.Name)}
            return not (names & writes) and call.func.id not in self._heap_changers()
        return self.is_isolated_construction(call)

    def _heap_changers(self: "_Translator") -> frozenset[str]:
        """Module functions that change objects, not only module names."""
        return frozenset(
            name
            for name, node in self.function_nodes.items()
            if any(
                (isinstance(sub, ast.Call) and (self.is_construction(sub) or self.is_user_method_call(sub)))
                or (isinstance(sub, ast.Attribute) and isinstance(sub.ctx, ast.Store))
                for sub in ast.walk(node)
            )
        )

    def is_isolated_construction(self: "_Translator", call: ast.Call) -> bool:
        """True for C(...) whose initialisation sets only the new object's own attributes."""
        if not self.is_construction(call):
            return False
        info = self.classes.by_name[call.func.id]  # type: ignore[attr-defined]
        for name in ("__init__", "__post_init__"):
            method = info.methods.get(name)
            if method is None:
                continue
            if method.node is None:
                return False
            self_name = method.node.args.args[0].arg if method.node.args.args else ""
            for sub in ast.walk(method.node):
                if isinstance(sub, ast.Call) and self.effects.changes_state(sub):
                    return False
                if (
                    isinstance(sub, ast.Attribute)
                    and isinstance(sub.ctx, ast.Store)
                    and not (isinstance(sub.value, ast.Name) and sub.value.id == self_name)
                ):
                    return False
                if isinstance(sub, ast.Global):
                    return False
        return True

    def is_construction(self: "_Translator", call: ast.Call) -> bool:
        return (
            isinstance(call.func, ast.Name)
            and call.func.id in self.classes.by_name
            and call.func.id not in self.function_nodes
        )

    def _construct(
        self: "_Translator",
        call: ast.Call,
        function: "_Function",
        env: str,
        renames: dict[str, str],
        then: Callable[[str, str], str],
    ) -> str:
        info = self.classes.check(call.func.id)  # type: ignore[attr-defined]
        if info.pydantic_fields is not None:
            raise TranslationError(
                f"tla-py doesn't translate constructing the Pydantic model {info.name}, whose validation it can't "
                f"model (line {call.lineno}); pass it in as a parameter instead"
            )
        operator, signature = self._initializer(info)
        try:
            binding = bind(call, info.name, signature, skip=1)
        except BindingError as error:
            raise TranslationError(str(error)) from error
        self._check_field_arguments(info, binding)
        assemble = self._assembler(binding)
        arguments = [self._expr(argument, function, env, renames, raw=True) for argument in binding.arguments]

        def run(values: list[str]) -> str:
            made = self._fresh("n")
            fresh = self._fresh("e")
            heap = f"{env}.{HEAP_FIELD}"
            allocate = (
                f"(LET {made} == NewObject({heap}, {info.ref(f'Len({heap}) + 1')}) IN "
                f"LET {fresh} == [{env} EXCEPT !.{HEAP_FIELD} = {made}.h] IN "
            )
            if operator is None:
                return allocate + then(fresh, f"{made}.r") + ")"
            self._require_method(operator)
            result = self._fresh("r")
            back = self._fresh("e")
            return (
                allocate + f"LET {result} == {self._entered(operator, [f'{made}.r', *assemble(values)], fresh)}"
                " IN "
                f"LET {back} == {self._copy_back(fresh, result)} IN "
                f'IF {result}.ctl = "raise" THEN Raise({back}, {result}.exc) ELSE {then(back, f"{made}.r")})'
            )

        return self._with_values(arguments, env, run)

    def _initializer(self: "_Translator", info: ClassInfo) -> tuple[str | None, inspect.Signature]:
        """The operator that runs C(...)'s __init__ (None for object's), and the signature to bind against."""
        method = info.methods.get("__init__")
        if method is not None and method.node is not None:
            return method.operator, inspect.signature(info.cls.__init__)  # type: ignore[misc]
        owner = next(base for base in info.cls.__mro__ if "__init__" in vars(base))
        if owner is object:
            return None, inspect.Signature([inspect.Parameter("self", inspect.Parameter.POSITIONAL_ONLY)])
        if dataclasses.is_dataclass(owner) and getattr(vars(owner)["__init__"], "__code__", None) is not None:
            return self._dataclass_initializer(info), inspect.signature(info.cls.__init__)  # type: ignore[misc]
        raise TranslationError(f"tla-py can't translate constructing {info.name}, whose __init__ is library code")

    def _dataclass_initializer(self: "_Translator", info: ClassInfo) -> str:
        """Write the __init__ a dataclass generates as a def, and register it like a method."""
        operator = method_operator(info.name, "__init__")
        if operator in self.method_nodes:
            return operator
        signature = inspect.signature(info.cls.__init__)  # type: ignore[misc]
        body: list[ast.stmt] = []
        for item in dataclasses.fields(info.cls):
            if isinstance(item.type, dataclasses.InitVar):
                raise TranslationError(f"tla-py doesn't translate the InitVar field {info.name}.{item.name}")
            value: ast.expr | None
            if item.default_factory is not dataclasses.MISSING:
                if item.default_factory not in FACTORIES:
                    raise TranslationError(
                        f"tla-py translates default_factory only as list, dict, set or tuple ({info.name}.{item.name})"
                    )
                made = ast.Call(func=ast.Name(id=item.default_factory.__name__, ctx=ast.Load()), args=[], keywords=[])
                sentinel = ast.Compare(
                    left=ast.Name(id=item.name, ctx=ast.Load()), ops=[ast.Is()],
                    comparators=[ast.Name(id=FACTORY_SENTINEL, ctx=ast.Load())],
                )  # fmt: skip
                value = (
                    ast.IfExp(test=sentinel, body=made, orelse=ast.Name(id=item.name, ctx=ast.Load()))
                    if item.init
                    else made
                )
            elif item.init:
                value = ast.Name(id=item.name, ctx=ast.Load())
            elif item.default is not dataclasses.MISSING:
                value = ast.Constant(value=item.default)
            else:
                value = None
            if value is not None:
                target = ast.Attribute(value=ast.Name(id="self", ctx=ast.Load()), attr=item.name, ctx=ast.Store())
                body.append(ast.Assign(targets=[target], value=value))
        post_init = info.methods.get("__post_init__")
        if post_init is not None:
            call = ast.Call(
                func=ast.Attribute(value=ast.Name(id="self", ctx=ast.Load()), attr="__post_init__", ctx=ast.Load()),
                args=[],
                keywords=[],
            )
            body.append(ast.Expr(value=call))
        parameters = list(signature.parameters.values())[1:]
        arguments = ast.arguments(
            posonlyargs=[],
            args=[
                ast.arg(arg="self"),
                *(ast.arg(arg=p.name) for p in parameters if p.kind is not inspect.Parameter.KEYWORD_ONLY),
            ],
            kwonlyargs=[ast.arg(arg=p.name) for p in parameters if p.kind is inspect.Parameter.KEYWORD_ONLY],
            kw_defaults=[None for p in parameters if p.kind is inspect.Parameter.KEYWORD_ONLY],
            defaults=[],
        )
        line = info.node.lineno if info.node else 1
        node = ast.FunctionDef(
            name="__init__",
            args=arguments,
            body=body or [ast.Pass()],
            decorator_list=[],
            returns=None,
            type_params=[],
            lineno=line,
        )
        ast.fix_missing_locations(node)
        self.method_nodes[operator] = node
        self.raw_store_functions.add(operator)
        return operator

    def _check_field_arguments(self: "_Translator", info: ClassInfo, binding: Binding) -> None:
        """A dataclass argument stored in a field changed in place must be a fresh container."""
        if not dataclasses.is_dataclass(info.cls):
            return
        for slot in binding.slots:
            if slot.parameter in self.attributes.mutated:
                for index in slot.arguments:
                    if not _is_fresh_value(binding.arguments[index]):
                        raise TranslationError(
                            f"{info.name}({slot.parameter}=...) stores a list, dict or set that the caller may "
                            f"share, and code changes .{slot.parameter} in place; pass a copy "
                            f"(line {binding.arguments[index].lineno})"
                        )

    # --------------------------------------------------------------- writing

    def _set_attribute(
        self: "_Translator", target: ast.Attribute, value: str, function: "_Function", env: str,
        renames: dict[str, str],
    ) -> str:  # fmt: skip
        writer = "WriteAttr" if function.name in self.raw_store_functions else "SetAttr"
        if not self.classes.is_used:
            raise TranslationError(f"tla-py can't set the attribute {ast.unparse(target)} (line {target.lineno})")

        def store(base: str, after: str, stored: str) -> str:
            written = self._fresh("s")
            heap = f"{after}.{HEAP_FIELD}"
            guard = (
                f'IF {base}.t # "ref" THEN Raise({env}, Gap("setting an attribute of a " \\o TypeName({base}))) ELSE '
                if writer == "WriteAttr"
                else ""
            )
            return (
                f'({guard}LET {written} == {writer}({heap}, {base}, "{target.attr}", {stored}) IN '
                f"IF IsExc({written}) THEN Raise({env}, {written}) ELSE [{after} EXCEPT !.{HEAP_FIELD} = {written}.h])"
            )

        return self._with_value(
            self._expr(target.value, function, env, renames),
            env,
            lambda base: self._stored(value, env, lambda after, stored: store(base, after, stored)),
        )

    def _attribute_update(
        self: "_Translator",
        root: AttributeRoot,
        keys: list[ast.expr],
        function: "_Function",
        env: str,
        renames: dict[str, str],
        change: Callable[[str, Callable[[str, str], str]], str],
        then: Callable[[str, str], str],
    ) -> str:
        """Change base.attr[k1]...[kn] in place and write the container back into the object."""
        if keys and root.attr not in self.attributes.deep:
            raise TranslationError(
                f"code changes a container inside .{root.attr} in place, and some assignment stores into "
                f".{root.attr} a container holding a list, dict or set another name may hold"
            )
        if root.attr not in self.attributes.safe:
            raise TranslationError(
                f"code changes .{root.attr} in place, and some assignment stores into .{root.attr} a list, dict or "
                "set another name may hold; assign it a fresh copy (list(...), dict(...), .copy()) wherever it is set"
            )
        heap = f"{env}.{HEAP_FIELD}"
        key_expressions = [self._expr(key, function, env, renames) for key in keys]

        def with_object(base: str) -> str:
            def descend(container: str, remaining: list[str], containers: list[str], key_values: list[str]) -> str:
                if not remaining:

                    def write(new_value: str, result: str) -> str:
                        value = new_value
                        for parent, key in zip(reversed(containers), reversed(key_values), strict=True):
                            value = f"SetItem({parent}, {key}, {value})"
                        written = self._fresh("s")
                        return (
                            f'(LET {written} == SetField({heap}, {base}, "{root.attr}", {value}) IN '
                            f"IF IsExc({written}) THEN Raise({env}, {written}) "
                            f"ELSE {then(f'[{env} EXCEPT !.{HEAP_FIELD} = {written}.h]', result)})"
                        )

                    return change(container, write)
                return self._with_value(
                    remaining[0],
                    env,
                    lambda key: self._with_value(
                        f"GetItem({container}, {key})",
                        env,
                        lambda item: descend(item, remaining[1:], [*containers, container], [*key_values, key]),
                    ),
                )

            return self._with_value(
                f'IF {base}.t # "ref" THEN Gap("changing an attribute of a " \\o TypeName({base})) '
                f'ELSE GetAttr({heap}, {base}, "{root.attr}")',
                env,
                lambda container: descend(container, key_expressions, [], []),
            )

        return self._with_value(self._expr(root.base, function, env, renames), env, with_object)


# Builtins that read a container and keep no reference to it, so passing x.items to them shares nothing.
NON_RETAINING = frozenset(
    {"len", "sum", "min", "max", "sorted", "list", "tuple", "set", "frozenset", "dict", "any", "all", "bool",
     "str", "repr", "isinstance", "print", "enumerate", "zip", "reversed", "iter"}
)  # fmt: skip


@dataclass(frozen=True)
class AttributeSafety:
    """Which attributes in-place changes may go through, given that TLA+ copies containers.

    safe: every assignment stores a fresh container and the value never escapes into another name,
    a return, an argument or a container, so the object is the only holder. deep: also every container
    inside it is fresh, so changing one nested level down is safe too.
    """

    mutated: frozenset[str]
    in_place: frozenset[str]
    names_in_place: frozenset[str]
    safe: frozenset[str]
    deep: frozenset[str]


def attribute_safety(tree: ast.Module) -> AttributeSafety:
    mutated: set[str] = set()
    in_place: set[str] = set()
    names_in_place: set[str] = set()
    unsafe: set[str] = set()
    shallow: set[str] = set()
    parents = {id(child): parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign | ast.AnnAssign) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Attribute) and not _is_fresh_value(node.value):
                    unsafe.add(target.attr)
                elif isinstance(target, ast.Attribute) and not _is_deeply_fresh(node.value):
                    shallow.add(target.attr)
        if isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Attribute):
            mutated.add(node.target.attr)
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
            depth = _escape_depth(node, parents)
            if depth == 0:
                unsafe.add(node.attr)
            elif depth is not None:
                shallow.add(node.attr)
        root = _changed_attribute(node)
        if root is not None:
            in_place.add(root)
        name = _changed_name(node)
        if name is not None:
            names_in_place.add(name)
    everything = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    safe = everything - unsafe
    return AttributeSafety(
        frozenset(mutated | in_place),
        frozenset(in_place),
        frozenset(names_in_place),
        frozenset(safe),
        frozenset(safe - shallow),
    )


def _escape_depth(node: ast.Attribute, parents: dict[int, ast.AST]) -> int | None:
    """How many item lookups below x.attr a value escapes (0: the container itself), or None if none does."""
    current: ast.expr = node
    depth = 0
    while isinstance(parent := parents.get(id(current)), ast.Subscript) and parent.value is current:
        current, depth = parent, depth + 1
    return depth if _escapes(current, parents) else None


def _escapes(node: ast.expr, parents: dict[int, ast.AST]) -> bool:
    """True when the value read by node may be held after the expression: bound, returned, passed or stored."""
    parent = parents.get(id(node))
    if isinstance(parent, ast.Assign | ast.AnnAssign | ast.NamedExpr | ast.Return | ast.Yield | ast.Starred):
        return getattr(parent, "value", None) is node
    if isinstance(parent, ast.List | ast.Tuple | ast.Set | ast.Dict):
        return True
    if isinstance(parent, ast.keyword):
        parent = parents.get(id(parent))
    if isinstance(parent, ast.Call) and parent.func is not node:
        return not (isinstance(parent.func, ast.Name) and parent.func.id in NON_RETAINING)
    return False


def _changed_name(node: ast.AST) -> str | None:
    """The variable a container change starts from: items in items.append(x) or items[k] = v."""
    if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store | ast.Del):
        target: ast.expr = node.value
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in BUILTIN_MUTATORS:
        target = node.func.value
    else:
        return None
    while isinstance(target, ast.Subscript):
        target = target.value
    return target.id if isinstance(target, ast.Name) else None


def _changed_attribute(node: ast.AST) -> str | None:
    if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store | ast.Del):
        target: ast.expr = node.value
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        target = node.func.value
    else:
        return None
    while isinstance(target, ast.Subscript):
        target = target.value
    return target.attr if isinstance(target, ast.Attribute) else None


def _is_deeply_fresh(value: ast.expr) -> bool:
    """A fresh container whose every element is a literal scalar or itself deeply fresh."""
    if isinstance(value, ast.List | ast.Tuple | ast.Set):
        return all(_is_deeply_fresh(element) or isinstance(element, ast.Constant) for element in value.elts)
    if isinstance(value, ast.Dict):
        return all(
            item is not None and (isinstance(item, ast.Constant) or _is_deeply_fresh(item))
            for item in [*value.keys, *value.values]
        )
    return isinstance(value, ast.Constant) or (
        isinstance(value, ast.Call)
        and isinstance(value.func, ast.Name)
        and value.func.id in ("dict", "list", "set")
        and not value.args
        and not value.keywords
    )


def _is_fresh_value(value: ast.expr) -> bool:
    """True when an expression builds a new container or is no container at all (a literal number or string)."""
    if isinstance(value, ast.Constant | ast.List | ast.Dict | ast.Set | ast.ListComp | ast.DictComp | ast.SetComp):
        return True
    if isinstance(value, ast.Tuple | ast.JoinedStr | ast.BinOp | ast.UnaryOp | ast.Compare | ast.BoolOp):
        return True
    if isinstance(value, ast.Call) and isinstance(value.func, ast.Name):
        return value.func.id in ("list", "dict", "set", "sorted", "tuple", "frozenset", "len", "str", "int", "bool")
    return isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and value.func.attr == "copy"


def _is_super(node: ast.expr) -> bool:
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "super"


def _is_none_type(node: ast.expr) -> bool:
    """type(None), the usual spelling of NoneType in an isinstance test."""
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "type"
        and len(node.args) == 1
        and isinstance(node.args[0], ast.Constant)
        and node.args[0].value is None
        and not node.keywords
    )

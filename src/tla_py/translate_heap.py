"""Translate lists, dicts and sets as heap objects: reading them, storing them, changing them in place.

Mixed into the translator; tla_py.heap holds the encoding and its TLA+ operators. An expression
evaluates to a plain value, or with raw to its references (what an assignment, an argument or a
container display keeps). A store moves the plain containers of a value into the heap; a change in
place writes the heap entry the receiver refers to, wherever the receiver came from.
"""

import ast
import builtins
import inspect
import re
from collections.abc import Callable
from enum import StrEnum
from typing import TYPE_CHECKING

from tla_py.binding import BindingError, bind
from tla_py.errors import TranslationError
from tla_py.lambdas import CLOSURE
from tla_py.library import READ_METHODS, string_literal
from tla_py.objects import HEAP_FIELD

if TYPE_CHECKING:
    from tla_py.translate import _Function, _Translator


# The name a call through a variable binds the bound method's container to, inside each arm.
BOUND = "__tlapy_bound__"
# The tuple of values the lambda a variable holds captured.
CAPTURES = "__tlapy_captures__"
# How translated code calls a translated function (_entered); the callees a function's code names, read back.
CALLEE = re.compile(r"\bCall\(F_(\w+), Env_")


class Use(StrEnum):
    """How a method uses an argument: as a value, stored in the container, or iterated into it."""

    VALUE = "value"
    STORE = "store"
    ITEMS = "items"


# How each method that changes its receiver uses each argument, by position.
METHOD_ARGUMENTS: dict[str, tuple[Use, ...]] = {
    "append": (Use.STORE,),
    "extend": (Use.ITEMS,),
    "insert": (Use.VALUE, Use.STORE),
    "pop": (Use.VALUE, Use.STORE),
    "remove": (Use.VALUE,),
    "clear": (),
    "add": (Use.VALUE,),
    "discard": (Use.VALUE,),
    "setdefault": (Use.VALUE, Use.STORE),
    "update": (Use.ITEMS,),
    "reverse": (),
    "sort": (Use.VALUE,),
}
# Built-in methods a value may hold bound to its receiver: x.append, d.get.
BINDABLE = frozenset(METHOD_ARGUMENTS) | frozenset(READ_METHODS)
# x op= y on a list or set changes it in place: the operator's own test of x, and the new container.
IN_PLACE: dict[type[ast.operator], tuple[str, str]] = {
    ast.Add: ('{x}.t = "list"', "LET m == MExtend({x}, {y}) IN IF IsExc(m) THEN m ELSE m.c"),
    ast.Mult: ('{x}.t = "list"', "Mul({x}, {y})"),
    ast.BitOr: ('{x}.t = "set" /\\ IsSet({y})', "BitOr({x}, {y})"),
    ast.BitAnd: ('{x}.t = "set" /\\ IsSet({y})', "BitAnd({x}, {y})"),
    ast.Sub: ('{x}.t = "set" /\\ IsSet({y})', "Sub({x}, {y})"),
    ast.BitXor: ('{x}.t = "set" /\\ IsSet({y})', "BitXor({x}, {y})"),
}


class HeapTranslation:
    """Translator methods for containers in the heap; self is the _Translator."""

    _used_values: tuple[frozenset[str], frozenset[str]] | None = None

    def _load(self: "_Translator", value: str, env: str) -> str:
        """The plain value of a read: what it refers to, copied out of the heap."""
        if f"{env}." not in value:
            return value
        loaded = f"Load({env}.{HEAP_FIELD}, {value})"
        if value in self.plain_reads:
            self.plain_reads.add(loaded)
        return loaded

    def _shallow(self: "_Translator", value: str, env: str) -> str:
        """The container a raw value refers to, its items still references: what indexing and iteration read."""
        return f"D({env}.{HEAP_FIELD}, {value})"

    def _is_stored(self: "_Translator", value: str) -> bool:
        """A value already as a store leaves it: a literal, or a read of state or of a parameter."""
        return self._is_plain(value) and not value.startswith("Load(")

    def _stored(self: "_Translator", value: str, env: str, then: Callable[[str, str], str]) -> str:
        """Store value: its plain containers move into the heap; then(env after, the value as stored)."""
        if self._is_stored(value):
            return then(env, value)
        stored, after = self._fresh("a"), self._fresh("e")
        return (
            f"(LET {stored} == Alloc({env}.{HEAP_FIELD}, {value}) IN "
            f"LET {after} == [{env} EXCEPT !.{HEAP_FIELD} = {stored}.h] IN {then(after, f'{stored}.v')})"
        )

    def _stored_all(self: "_Translator", values: list[str], env: str, then: Callable[[str, list[str]], str]) -> str:
        if not values:
            return then(env, [])
        return self._stored(
            values[0],
            env,
            lambda after, first: self._stored_all(values[1:], after, lambda last, rest: then(last, [first, *rest])),
        )

    def _entered(self: "_Translator", operator: str, values: list[str], env: str) -> str:
        """F_op run on a new env from env, its parameters bound to values, stored first."""
        if all(self._is_stored(value) for value in values):
            return f"Call(F_{operator}, Env_{operator}({', '.join([env, *values])}))"
        stored = self._fresh("al")
        bound = [f"{stored}.v[{index}]" for index in range(1, len(values) + 1)]
        return (
            f"(LET {stored} == AllocSeq({env}.{HEAP_FIELD}, <<{', '.join(values)}>>) IN "
            f"Call(F_{operator}, Env_{operator}([{env} EXCEPT !.{HEAP_FIELD} = {stored}.h], {', '.join(bound)})))"
        )

    def _returned(self: "_Translator", result: str, env: str, *, raw: bool) -> str:
        """What a call run inside an expression returns, against the caller's heap: raw, or as a plain value."""
        lift = "Lift" if raw else "LiftLoad"
        return f"{lift}({env}.{HEAP_FIELD}, {result}.{HEAP_FIELD}, {result}.ret)"

    def _values_used(self: "_Translator") -> tuple[frozenset[str], frozenset[str]]:
        """The built-in method names read as values (x.append, not x.append(...)), and the module functions
        named as values: what a call through a variable may run."""
        if self._used_values is None:
            nodes = [*self.function_nodes.values(), *self.method_nodes.values()]
            called = {id(sub.func) for node in nodes for sub in ast.walk(node) if isinstance(sub, ast.Call)}
            methods: set[str] = set()
            functions: set[str] = set()
            for node in nodes:
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) and sub.func.id == CLOSURE:
                        functions.add(sub.args[0].value)  # type: ignore[attr-defined]
                        continue
                    if id(sub) in called or not isinstance(getattr(sub, "ctx", None), ast.Load):
                        continue
                    if isinstance(sub, ast.Attribute) and sub.attr in BINDABLE:
                        methods.add(sub.attr)
                    elif isinstance(sub, ast.Name) and isinstance(self.function_nodes.get(sub.id), ast.FunctionDef):
                        functions.add(sub.id)
            self._used_values = (frozenset(methods), frozenset(functions))
        return self._used_values

    def _bound_method(
        self: "_Translator", node: ast.Attribute, function: "_Function", env: str, renames: dict[str, str]
    ) -> str:
        """x.append as a value: the method bound to the container x refers to; an object's attribute as before."""
        receiver = self._fresh("bm")
        bound = f'[t |-> "bound", r |-> {receiver}, m |-> "{node.attr}"]'
        attribute = self._attribute(node, function, env, renames) if self.classes.is_used else bound
        return (
            f"(LET {receiver} == {self._expr(node.value, function, env, renames, raw=True)} IN "
            f'IF IsExc({receiver}) THEN {receiver} ELSE IF {receiver}.t = "ref" THEN {attribute} '
            # A namedtuple's field named like a method (items, count) is the field.
            f'ELSE IF {receiver}.t = "tuple" /\\ "f" \\in DOMAIN {receiver} THEN NtField({receiver}, "{node.attr}") '
            f"ELSE {bound})"
        )

    def is_dynamic_call(self: "_Translator", call: ast.Call, function: "_Function", renames: dict[str, str]) -> bool:
        """A call through a variable: write(x) after write = parts.append, or a function passed as an argument."""
        return (
            isinstance(call.func, ast.Name)
            and call.func.id not in self.function_nodes
            and (call.func.id in function.locals or call.func.id in renames or call.func.id in self.state)
        )

    def _dynamic_call(
        self: "_Translator",
        call: ast.Call,
        function: "_Function",
        env: str,
        renames: dict[str, str],
        then: Callable[[str, str], str] | None,
    ) -> str:
        """Call what a variable holds: a bound method runs on its container, a function value runs. With then,
        a statement; without, an expression, where a method that changes its container stops the check."""
        methods, functions = self._values_used()
        callee = self._fresh("f")
        field = self._fresh("bound")
        function.extra_fields.append(field)
        captures = self._fresh("cap")
        function.extra_fields.append(captures)
        inner = {**renames, BOUND: field, CAPTURES: captures}
        arm_env = self._fresh("e")
        arms = []
        for method in sorted(methods):
            if then is None and method in METHOD_ARGUMENTS:
                body = f'Gap("calling .{method} through a variable inside an expression; call it in a statement")'
            else:
                target = ast.Attribute(value=ast.Name(id=BOUND, ctx=ast.Load()), attr=method, ctx=ast.Load())
                made = ast.fix_missing_locations(
                    ast.copy_location(ast.Call(func=target, args=call.args, keywords=call.keywords), call)
                )
                body = self._arm(made, function, arm_env, inner, then)
            arms.append(f'{callee}.t = "bound" /\\ {callee}.m = "{method}" -> {body}')
        for name in sorted(functions):
            self._require(name)
            # A lambda's captured values come first, read from the closure's tuple.
            count = self.lambdas[name].captures if name in self.lambdas else 0
            captured = [
                ast.Subscript(
                    value=ast.Name(id=CAPTURES, ctx=ast.Load()), slice=ast.Constant(value=index), ctx=ast.Load()
                )
                for index in range(count)
            ]
            made = ast.fix_missing_locations(
                ast.copy_location(
                    ast.Call(
                        func=ast.Name(id=name, ctx=ast.Load()), args=[*captured, *call.args], keywords=call.keywords
                    ),
                    call,
                )
            )
            try:
                bind(made, name, inspect.signature(self._definition(name, as_callee=True)))
            except BindingError as error:
                # Python raises when the call runs; the value may never be this function.
                body = self._raised(f'Err("TypeError", {string_literal(str(error))})', arm_env, then)
            else:
                body = self._arm(made, function, arm_env, inner, then)
            arms.append(f'{callee}.t = "fn" /\\ {callee}.n = "{name}" -> {body}')
        unknown = 'Gap("calling a value tla-py doesn\'t model calling")'
        arms.append(f"OTHER -> {self._raised(unknown, env, then)}")
        dispatch = "CASE " + "\n    [] ".join(arms) if len(arms) > 1 else arms[0].removeprefix("OTHER -> ")
        reached = (
            f'[{env} EXCEPT !.{field} = IF {callee}.t = "bound" THEN {callee}.r ELSE PyNone, '
            f'!.{captures} = IF {callee}.t = "fn" /\\ "c" \\in DOMAIN {callee} THEN PyTuple({callee}.c) ELSE PyNone]'
        )
        return self._with_value(
            self._expr(call.func, function, env, renames, raw=True),
            env,
            lambda value: f"(LET {callee} == {value} IN LET {arm_env} == {reached} IN {dispatch})",
        )

    def _arm(
        self: "_Translator",
        call: ast.Call,
        function: "_Function",
        env: str,
        renames: dict[str, str],
        then: Callable[[str, str], str] | None,
    ) -> str:
        """One callee a call through a variable may reach; code tla-py can't translate stops only if reached."""
        built = (len(self.definitions), len(self.recursive))
        try:
            return self._run(call, function, env, renames, then)
        except TranslationError as error:
            del self.definitions[built[0] :], self.recursive[built[1] :]
            return self._raised(f"Gap({string_literal(str(error))})", env, then)

    @staticmethod
    def _raised(exception: str, env: str, then: Callable[[str, str], str] | None) -> str:
        """An arm that raises: the exception as an expression's value, or raised by a statement."""
        return exception if then is None else f"Raise({env}, {exception})"

    def _run(
        self: "_Translator",
        call: ast.Call,
        function: "_Function",
        env: str,
        renames: dict[str, str],
        then: Callable[[str, str], str] | None,
    ) -> str:
        if then is None:
            return self._expr(call, function, env, renames, raw=True)
        return self._effect(call, function, env, renames, then)

    def is_advance(self: "_Translator", call: ast.Call) -> bool:
        """next(it) or next(it, default) on an iterator a name holds: a change of the heap, so a statement."""
        return (
            isinstance(call.func, ast.Name)
            and call.func.id == "next"
            and call.func.id not in self.function_nodes
            and getattr(self.model.module, "next", builtins.next) is builtins.next
            and 1 <= len(call.args) <= 2
            and not call.keywords
            and not isinstance(call.args[0], ast.GeneratorExp)
        )

    def _advance(
        self: "_Translator",
        call: ast.Call,
        function: "_Function",
        env: str,
        renames: dict[str, str],
        then: Callable[[str, str], str],
    ) -> str:
        """next(it[, default]): the iterator's next item, the heap after it advanced; default once it is used up."""
        values = [self._expr(argument, function, env, renames, raw=True) for argument in call.args]

        def run(evaluated: list[str]) -> str:
            step, after = self._fresh("nx"), self._fresh("e")
            ended = f'IsExc({step}.x) /\\ {step}.x.cls = "StopIteration"'
            fallback = f"IF {ended} THEN {then(after, evaluated[1])} ELSE " if len(evaluated) == 2 else ""
            return (
                f"(LET {step} == NextOf({env}.{HEAP_FIELD}, {evaluated[0]}) IN "
                f"LET {after} == [{env} EXCEPT !.{HEAP_FIELD} = {step}.h] IN "
                f"IF IsExc({step}.x) THEN ({fallback}Raise({after}, {step}.x)) ELSE {then(after, f'{step}.x')})"
            )

        return self._with_values(values, env, run)

    def _change_container(
        self: "_Translator",
        container: str,
        arguments: list[tuple[str, Use]],
        env: str,
        change: Callable[[str, list[str], str], str],
        then: Callable[[str, str], str],
    ) -> str:
        """Change in place the container a raw value refers to, after evaluating the arguments in order.

        change(container, arguments, heap) is the outcome: an exception, or MethodResult(new container, result).
        A container nothing holds (a display's value) changes and is gone, as in Python.
        """

        def run(evaluated: list[str]) -> str:
            target, values = evaluated[0], evaluated[1:]
            kept = [value for value, (_, use) in zip(values, arguments, strict=True) if use is not Use.VALUE]

            def apply(after: str, stored: list[str]) -> str:
                heap = f"{after}.{HEAP_FIELD}"
                pending = iter(stored)
                final = []
                for value, (_, use) in zip(values, arguments, strict=True):
                    if use is Use.VALUE:
                        final.append(value)
                    else:
                        item = next(pending)
                        final.append(item if use is Use.STORE else f"D({heap}, {item})")
                outcome = self._fresh("m")
                return (
                    f"(LET {outcome} == {change(f'D({heap}, {target})', final, heap)} IN "
                    f"IF IsExc({outcome}) THEN Raise({env}, {outcome}) ELSE "
                    f"{then(f'[{after} EXCEPT !.{HEAP_FIELD} = HPut({heap}, {target}, {outcome}.c)]', f'{outcome}.r')})"
                )

            return self._stored_all(kept, env, apply)

        return self._with_values([container, *(expression for expression, _ in arguments)], env, run)

    def _heap_method(
        self: "_Translator",
        call: ast.Call,
        method: str,
        operator: Callable[[list[str]], str],
        function: "_Function",
        env: str,
        renames: dict[str, str],
        then: Callable[[str, str], str],
    ) -> str:
        """receiver.method(...) for a list, dict or set method that changes its receiver in place."""
        uses = METHOD_ARGUMENTS[method]
        arguments = [
            (self._expr(argument, function, env, renames, raw=use is not Use.VALUE), use)
            for argument, use in zip(call.args, uses, strict=False)
        ]

        def change(container: str, values: list[str], heap: str) -> str:
            if method == "remove":
                return f"MRemoveH({heap}, {container}, {values[0]})"
            return operator([container, *values])

        receiver = self._expr(call.func.value, function, env, renames, raw=True)  # type: ignore[attr-defined]
        return self._change_container(receiver, arguments, env, change, then)

    def _heap_item(
        self: "_Translator",
        target: ast.Subscript,
        function: "_Function",
        env: str,
        renames: dict[str, str],
        change: Callable[[str, str, str], str],
    ) -> str:
        """container[key] = ..., del container[key] and the like: change(container, key, heap) is the new
        container or an exception."""
        container = self._expr(target.value, function, env, renames, raw=True)
        key = self._expr(target.slice, function, env, renames)

        def result(value: str, values: list[str], heap: str) -> str:
            changed = self._fresh("n")
            return (
                f"(LET {changed} == {change(value, values[0], heap)} IN "
                f"IF IsExc({changed}) THEN {changed} ELSE MethodResult({changed}, PyNone))"
            )

        return self._change_container(container, [(key, Use.VALUE)], env, result, lambda new_env, _result: new_env)

    def _heap_augmented(
        self: "_Translator",
        target: ast.expr,
        op: ast.operator,
        value: ast.expr,
        operator: str,
        function: "_Function",
        env: str,
        renames: dict[str, str],
    ) -> str:
        """target op= value: a list or set the target refers to changes in place; any other value is replaced."""
        test, in_place = IN_PLACE.get(type(op), ("FALSE", ""))

        def combined(old: str, right: str, heap: str) -> str:
            x, y = f"D({heap}, {old})", f"D({heap}, {right})"
            replaced = f"{operator}({x}, {y})"
            if not in_place:
                return f'[t |-> "new", v |-> {replaced}]'
            return (
                f'IF {old}.t = "cref" /\\ {test.format(x=x, y=y)} '
                f'THEN [t |-> "same", c |-> {in_place.format(x=x, y=y)}] '
                f'ELSE [t |-> "new", v |-> {replaced}]'
            )

        def finish(old: str, after: str, right: str, write: Callable[[str, str], str]) -> str:
            heap = f"{after}.{HEAP_FIELD}"
            outcome = self._fresh("u")
            return (
                f"(LET {outcome} == {combined(old, right, heap)} IN "
                f'IF {outcome}.t = "same" THEN (IF IsExc({outcome}.c) THEN Raise({env}, {outcome}.c) '
                f"ELSE [{after} EXCEPT !.{HEAP_FIELD} = HPut({heap}, {old}, {outcome}.c)]) "
                f"ELSE IF IsExc({outcome}.v) THEN Raise({env}, {outcome}.v) ELSE {write(after, f'{outcome}.v')})"
            )

        right = self._expr(value, function, env, renames, raw=True)
        if isinstance(target, ast.Name | ast.Attribute):
            old = self._expr(target, function, env, renames, raw=True)
            return self._with_value(
                old,
                env,
                lambda current: self._with_value(
                    right,
                    env,
                    lambda new_right: self._stored(
                        new_right,
                        env,
                        lambda after, stored: finish(
                            current,
                            after,
                            stored,
                            lambda last, new: self._assign_in(target, new, function, last, renames),
                        ),
                    ),
                ),
            )
        if isinstance(target, ast.Subscript):
            container = self._expr(target.value, function, env, renames, raw=True)
            key = self._expr(target.slice, function, env, renames)

            def with_item(values: list[str]) -> str:
                base, index = values
                return self._with_value(
                    # d[k] += 1 reads d[k] as d[k] does: a dict subclass's __missing__ runs.
                    self._missing_or(base, index, f"GetItem({self._shallow(base, env)}, {index})", function, env),
                    env,
                    lambda current: self._with_value(
                        right,
                        env,
                        lambda new_right: self._stored(
                            new_right,
                            env,
                            lambda after, stored: finish(
                                current,
                                after,
                                stored,
                                lambda last, new: self._stored(
                                    new,
                                    last,
                                    lambda final, kept: self._with_value(
                                        f"SetItem(D({final}.{HEAP_FIELD}, {base}), {index}, {kept})",
                                        env,
                                        lambda changed: (
                                            f"[{final} EXCEPT !.{HEAP_FIELD} = "
                                            f"HPut({final}.{HEAP_FIELD}, {base}, {changed})]"
                                        ),
                                    ),
                                ),
                            ),
                        ),
                    ),
                )

            return self._with_values([container, key], env, with_item)
        raise AssertionError(f"augmented assignment to {type(target).__name__}")

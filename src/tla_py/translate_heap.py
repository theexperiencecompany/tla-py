"""Translate lists, dicts and sets as heap objects: reading them, storing them, changing them in place.

Mixed into the translator; tla_py.heap holds the encoding and its TLA+ operators. An expression
evaluates to a plain value, or with raw to its references (what an assignment, an argument or a
container display keeps). A store moves the plain containers of a value into the heap; a change in
place writes the heap entry the receiver refers to, wherever the receiver came from.
"""

import ast
import builtins
from collections.abc import Callable
from enum import StrEnum
from typing import TYPE_CHECKING

from tla_py.objects import HEAP_FIELD

if TYPE_CHECKING:
    from tla_py.translate import _Function, _Translator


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

    holds_containers: bool

    @property
    def has_heap(self: "_Translator") -> bool:
        """Is there a heap: objects of the model's classes, or lists, dicts and sets as heap objects?"""
        return self.classes.is_used or self.holds_containers

    def _load(self: "_Translator", value: str, env: str) -> str:
        """The plain value of a read: what it refers to, copied out of the heap."""
        if not self.holds_containers or f"{env}." not in value:
            return value
        loaded = f"Load({env}.{HEAP_FIELD}, {value})"
        if value in self.plain_reads:
            self.plain_reads.add(loaded)
        return loaded

    def _shallow(self: "_Translator", value: str, env: str) -> str:
        """The container a raw value refers to, its items still references: what indexing and iteration read."""
        if not self.holds_containers:
            return value
        return f"D({env}.{HEAP_FIELD}, {value})"

    def _is_stored(self: "_Translator", value: str) -> bool:
        """A value already as a store leaves it: a literal, or a read of state or of a parameter."""
        return self._is_plain(value) and not value.startswith("Load(")

    def _stored(self: "_Translator", value: str, env: str, then: Callable[[str, str], str]) -> str:
        """Store value: its plain containers move into the heap; then(env after, the value as stored)."""
        if not self.holds_containers or self._is_stored(value):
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
        state = [env] if self.state else []
        if not self.holds_containers or all(self._is_stored(value) for value in values):
            return f"F_{operator}(Env_{operator}({', '.join([*state, *values])}))"
        stored = self._fresh("al")
        bound = [f"{stored}.v[{index}]" for index in range(1, len(values) + 1)]
        return (
            f"(LET {stored} == AllocSeq({env}.{HEAP_FIELD}, <<{', '.join(values)}>>) IN "
            f"F_{operator}(Env_{operator}([{env} EXCEPT !.{HEAP_FIELD} = {stored}.h], {', '.join(bound)})))"
        )

    def _returned(self: "_Translator", result: str, env: str, *, raw: bool) -> str:
        """What a call run inside an expression returns, against the caller's heap: raw, or as a plain value."""
        if not self.holds_containers:
            return f"{result}.ret"
        lift = "Lift" if raw else "LiftLoad"
        return f"{lift}({env}.{HEAP_FIELD}, {result}.{HEAP_FIELD}, {result}.ret)"

    def is_advance(self: "_Translator", call: ast.Call) -> bool:
        """next(it) or next(it, default) on an iterator a name holds: a change of the heap, so a statement."""
        return (
            self.holds_containers
            and isinstance(call.func, ast.Name)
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
            return operator([container, *values]).replace("LAMBDA x: x,", f"LAMBDA x: Load({heap}, x),")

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
                    f"GetItem({self._shallow(base, env)}, {index})",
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

"""Bind a call's arguments to a def's parameters at translation time, as Python binds them at run time.

Positional arguments fill positional parameters in order and overflow into *args; keywords
fill named parameters and overflow into **kwargs; what is left takes its default. The
arguments are evaluated in source order (Python's order), whatever parameter they bind.
"""

import ast
import inspect
from dataclasses import dataclass

POSITIONAL_KINDS = (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)


class BindingError(Exception):
    """A call that raises TypeError every time it runs, or one tla-py can't bind statically."""


@dataclass(frozen=True)
class Slot:
    """How one parameter gets its value: an argument, several (for *args or **kwargs), or its default."""

    parameter: str
    kind: inspect._ParameterKind
    arguments: tuple[int, ...] = ()
    keys: tuple[str, ...] = ()
    default: object = inspect.Parameter.empty
    # Item n of the *x argument (1-based), for a parameter it may fill; for *args, the items from n on.
    star_item: int | None = None


@dataclass(frozen=True)
class Binding:
    """The argument expressions in evaluation order, and the slot each parameter is filled from."""

    arguments: tuple[ast.expr, ...]
    slots: tuple[Slot, ...]
    # The *x argument's index, and how many items it may hold: at least, and at most (None: any).
    star: tuple[int, int, int | None] | None = None


def parameter_names(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    """Every parameter of a def, in the order inspect.signature lists them."""
    arguments = node.args
    names = [argument.arg for argument in [*arguments.posonlyargs, *arguments.args]]
    names += [arguments.vararg.arg] if arguments.vararg else []
    names += [argument.arg for argument in arguments.kwonlyargs]
    names += [arguments.kwarg.arg] if arguments.kwarg else []
    return names


def bind(call: ast.Call, name: str, signature: inspect.Signature, *, skip: int = 0) -> Binding:
    """Bind call to a function with this signature; skip leading parameters already bound (self).

    A *x last among the positional arguments fills the positional parameters left, in order, then *args;
    how many items it holds is known only as the call runs, so the binding says how many it may hold."""
    starred = [index for index, argument in enumerate(call.args) if isinstance(argument, ast.Starred)]
    if any(keyword.arg is None for keyword in call.keywords) or starred not in ([], [len(call.args) - 1]):
        raise BindingError(
            f"tla-py translates **x in a call, and *x anywhere but last among its positional arguments, only in "
            f"a def's parameters ({name}, line {call.lineno})"
        )
    parameters = list(signature.parameters.values())[skip:]
    written = [
        *((argument, None) for argument in call.args),
        *((keyword.value, keyword.arg) for keyword in call.keywords),
    ]
    # Source order; a generated argument (a lowering's temporary) has no column, and keeps written order.
    has_columns = all(hasattr(expression, "col_offset") for expression, _keyword in written)
    ordered = sorted(written, key=lambda pair: (pair[0].lineno, pair[0].col_offset)) if has_columns else written
    index_of = {id(expression): index for index, (expression, _keyword) in enumerate(ordered)}
    positional = [index_of[id(argument)] for argument in call.args]
    keywords = {keyword.arg: index_of[id(keyword.value)] for keyword in call.keywords if keyword.arg is not None}
    star = positional.pop() if starred else None
    slots: list[Slot] = []
    items = 0
    least, most = 0, 0
    for parameter in parameters:
        kind = parameter.kind
        if star is not None and not positional and kind in POSITIONAL_KINDS:
            if parameter.name in keywords:
                raise BindingError(
                    f"tla-py can't tell whether *x in the call to {name} on line {call.lineno} also gives "
                    f"{parameter.name}, which a keyword gives"
                )
            items += 1
            most += 1
            if parameter.default is inspect.Parameter.empty:
                least = items
            slots.append(Slot(parameter.name, kind, (star,), default=parameter.default, star_item=items))
            continue
        if star is not None and kind is inspect.Parameter.VAR_POSITIONAL:
            slots.append(Slot(parameter.name, kind, (*positional, star), star_item=items + 1))
            positional = []
            most = -1
            continue
        if kind is inspect.Parameter.VAR_POSITIONAL:
            slots.append(Slot(parameter.name, kind, tuple(positional)))
            positional = []
            continue
        if kind is inspect.Parameter.VAR_KEYWORD:
            extra = dict(keywords)
            slots.append(Slot(parameter.name, kind, tuple(extra.values()), tuple(extra)))
            keywords = {}
            continue
        if kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD) and positional:
            if kind is inspect.Parameter.POSITIONAL_OR_KEYWORD and parameter.name in keywords:
                raise BindingError(f"the call to {name} on line {call.lineno} gives {parameter.name} twice")
            slots.append(Slot(parameter.name, kind, (positional.pop(0),)))
        elif kind is not inspect.Parameter.POSITIONAL_ONLY and parameter.name in keywords:
            slots.append(Slot(parameter.name, kind, (keywords.pop(parameter.name),)))
        elif parameter.default is not inspect.Parameter.empty:
            slots.append(Slot(parameter.name, kind, default=parameter.default))
        else:
            raise BindingError(f"the call to {name} on line {call.lineno} has no value for {parameter.name}")
    if positional:
        raise BindingError(f"the call to {name} on line {call.lineno} passes too many positional arguments")
    star_range = None if star is None else (star, least, None if most < 0 else most)
    if keywords:
        raise BindingError(f"the call to {name} on line {call.lineno} passes unknown keywords {sorted(keywords)}")
    return Binding(tuple(expression for expression, _keyword in ordered), tuple(slots), star_range)

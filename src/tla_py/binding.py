"""Bind a call's arguments to a def's parameters at translation time, as Python binds them at run time.

Positional arguments fill positional parameters in order and overflow into *args; keywords
fill named parameters and overflow into **kwargs; what is left takes its default. The
arguments are evaluated in source order (Python's order), whatever parameter they bind.
"""

import ast
import inspect
from dataclasses import dataclass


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


@dataclass(frozen=True)
class Binding:
    """The argument expressions in evaluation order, and the slot each parameter is filled from."""

    arguments: tuple[ast.expr, ...]
    slots: tuple[Slot, ...]


def parameter_names(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    """Every parameter of a def, in the order inspect.signature lists them."""
    arguments = node.args
    names = [argument.arg for argument in [*arguments.posonlyargs, *arguments.args]]
    names += [arguments.vararg.arg] if arguments.vararg else []
    names += [argument.arg for argument in arguments.kwonlyargs]
    names += [arguments.kwarg.arg] if arguments.kwarg else []
    return names


def bind(call: ast.Call, name: str, signature: inspect.Signature, *, skip: int = 0) -> Binding:
    """Bind call to a function with this signature; skip leading parameters already bound (self)."""
    if any(isinstance(argument, ast.Starred) for argument in call.args) or any(
        keyword.arg is None for keyword in call.keywords
    ):
        raise BindingError(
            f"tla-py translates *x and **x in a call only in a def's parameters ({name}, line {call.lineno})"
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
    slots: list[Slot] = []
    for parameter in parameters:
        kind = parameter.kind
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
    if keywords:
        raise BindingError(f"the call to {name} on line {call.lineno} passes unknown keywords {sorted(keywords)}")
    return Binding(tuple(expression for expression, _keyword in ordered), tuple(slots))

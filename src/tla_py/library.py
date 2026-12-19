"""The built-in and library calls tla-py translates, each to the PyLib operator that does what CPython does.

A method of a built-in type is looked up by name, since the receiver's type is known only when the model
runs: its operator dispatches on the receiver and raises AttributeError for a type without the method. A
module-level function or object (math.floor, a logger) is looked up by the Python object the name refers
to when the module is loaded, never by the name the code happens to give it.
"""

import ast
import builtins
import functools
import json
import logging
import math
import tomllib
from dataclasses import dataclass
from pathlib import Path

NO_ARG = "NoArg"


class BindingError(Exception):
    """A call whose arguments don't fit the callee's parameters."""


@dataclass(frozen=True)
class Param:
    name: str
    positional: bool
    keyword: bool
    optional: bool
    default: str = NO_ARG


@dataclass(frozen=True)
class Callee:
    """A callable: its parameters and the TLA+ of a call, a template over {self} and the parameter names."""

    params: tuple[Param, ...]
    template: str
    # Parameters that take a function (key=): translated to a TLA+ LAMBDA, not evaluated as a value.
    functions: frozenset[str] = frozenset()


def signature(spec: str, template: str, *, defaults: dict[str, str] | None = None, functions: str = "") -> Callee:
    """Parse "a, b=, /, c=, *, key=" in Python's notation: = marks an optional parameter."""
    names = [part.strip() for part in spec.split(",") if part.strip()]
    slash = names.index("/") if "/" in names else -1
    star = names.index("*") if "*" in names else len(names)
    params = tuple(
        Param(
            name=name.rstrip("="),
            positional=index < star,
            keyword=index > slash,
            optional=name.endswith("="),
            default=(defaults or {}).get(name.rstrip("="), NO_ARG),
        )
        for index, name in enumerate(names)
        if name not in ("/", "*")
    )
    return Callee(params, template, frozenset(functions.split()))


def bind(callee: Callee, call: ast.Call) -> list[tuple[Param, ast.expr | None]]:
    """Match a call's arguments to the callee's parameters, in parameter order; None for an omitted one."""
    if any(isinstance(argument, ast.Starred) for argument in call.args) or any(k.arg is None for k in call.keywords):
        raise BindingError("*args or **kwargs")
    positional = [param for param in callee.params if param.positional]
    if len(call.args) > len(positional):
        raise BindingError(f"{len(call.args)} positional arguments")
    given: dict[str, ast.expr] = {param.name: argument for param, argument in zip(positional, call.args, strict=False)}
    by_name = {param.name: param for param in callee.params}
    for keyword in call.keywords:
        param = by_name.get(keyword.arg or "")
        if param is None or not param.keyword or param.name in given:
            raise BindingError(f"the keyword {keyword.arg}")
        given[param.name] = keyword.value
    for param in callee.params:
        if not param.optional and param.name not in given:
            raise BindingError(f"no value for {param.name}")
    return [(param, given.get(param.name)) for param in callee.params]


def _strip(name: str, left: str, right: str) -> Callee:
    return signature("chars=, /", f'MStrip({{self}}, {{chars}}, "{name}", {left}, {right})')


def _search(name: str) -> Callee:
    return signature("sub, start=, end=, /", f'MFind({{self}}, {{sub}}, {{start}}, {{end}}, "{name}")')


def _predicate(name: str, characters: str) -> Callee:
    return signature("", f'MIsClass({{self}}, "{name}", {characters})')


# Methods of built-in types that return a value and leave their receiver alone.
READ_METHODS: dict[str, Callee] = {
    "strip": _strip("strip", "TRUE", "TRUE"),
    "lstrip": _strip("lstrip", "TRUE", "FALSE"),
    "rstrip": _strip("rstrip", "FALSE", "TRUE"),
    "lower": signature("", "MLower({self})"),
    "upper": signature("", "MUpper({self})"),
    "casefold": signature("", "MCasefold({self})"),
    "swapcase": signature("", "MSwapcase({self})"),
    "capitalize": signature("", "MCapitalize({self})"),
    "title": signature("", "MTitle({self})"),
    "isdigit": _predicate("isdigit", "Digits"),
    "isdecimal": _predicate("isdecimal", "Digits"),
    "isnumeric": _predicate("isnumeric", "Digits"),
    "isalpha": _predicate("isalpha", "Letters"),
    "isalnum": _predicate("isalnum", "Letters \\cup Digits"),
    "isspace": _predicate("isspace", '{{" "}}'),
    "isascii": signature("", 'IF {self}.t = "str" THEN PyBool(TRUE) ELSE NoAttribute({self}, "isascii")'),
    "isupper": signature("", "MIsUpper({self})"),
    "islower": signature("", "MIsLower({self})"),
    "isidentifier": signature("", "MIsIdentifier({self})"),
    "find": _search("find"),
    "rfind": _search("rfind"),
    "rindex": _search("rindex"),
    "index": signature("sub, start=, end=, /", "MIndexAny({self}, {sub}, {start}, {end})"),
    "count": signature("sub, start=, end=, /", "MCountAny({self}, {sub}, {start}, {end})"),
    "startswith": signature("prefix, start=, end=, /", 'MStartsEnds({self}, {prefix}, {start}, {end}, "startswith")'),
    "endswith": signature("suffix, start=, end=, /", 'MStartsEnds({self}, {suffix}, {start}, {end}, "endswith")'),
    "replace": signature("old, new, count=, /", "MReplace({self}, {old}, {new}, {count})"),
    "split": signature("sep=, maxsplit=", 'MSplit({self}, {sep}, {maxsplit}, "split")'),
    "rsplit": signature("sep=, maxsplit=", 'MSplit({self}, {sep}, {maxsplit}, "rsplit")'),
    "partition": signature("sep, /", 'MPartition({self}, {sep}, "partition")'),
    "rpartition": signature("sep, /", 'MPartition({self}, {sep}, "rpartition")'),
    "removeprefix": signature("prefix, /", 'MRemoveAffix({self}, {prefix}, "removeprefix")'),
    "removesuffix": signature("suffix, /", 'MRemoveAffix({self}, {suffix}, "removesuffix")'),
    "join": signature("iterable, /", "MJoin({self}, {iterable})"),
    "ljust": signature("width, fillchar=, /", 'MJustify({self}, {width}, {fillchar}, "ljust")'),
    "rjust": signature("width, fillchar=, /", 'MJustify({self}, {width}, {fillchar}, "rjust")'),
    "center": signature("width, fillchar=, /", 'MJustify({self}, {width}, {fillchar}, "center")'),
    "zfill": signature("width, /", "MZfill({self}, {width})"),
    "get": signature("key, default=, /", "MGet({self}, {key}, {default})", defaults={"default": "PyNone"}),
    "keys": signature("", "MKeys({self})"),
    "values": signature("", "MValues({self})"),
    "items": signature("", "MItems({self})"),
    "copy": signature("", "MCopy({self})"),
}

# Built-in functions by the object they are, so a module that rebinds the name is not mistaken for them.
BUILTIN_FUNCTIONS: dict[object, Callee] = {
    builtins.str: signature("object=, /", 'IF ~Given({object}) THEN PyStr("") ELSE StrOf({object})'),
    builtins.repr: signature("obj, /", "ReprOf({obj})"),
    builtins.int: signature("x=, /", "IF ~Given({x}) THEN PyInt(0) ELSE PyIntOf({x})"),
    builtins.ord: signature("c, /", "PyOrd({c})"),
    builtins.chr: signature("i, /", "PyChr({i})"),
    builtins.divmod: signature("a, b, /", "PyDivmod({a}, {b})"),
    builtins.pow: signature("base, exp, /", "PyPow({base}, {exp})"),
    builtins.round: signature("number, /", "PyRound({number})"),
    math.floor: signature("x, /", 'MathInt({x}, "floor")'),
    math.ceil: signature("x, /", 'MathInt({x}, "ceil")'),
    math.trunc: signature("x, /", 'MathInt({x}, "trunc")'),
    math.gcd: signature("a, b, /", "MathGcd({a}, {b})"),
    json.dumps: signature(
        "obj, *, sort_keys=, separators=",
        "JsonDumps({obj}, {sort_keys}, {separators})",
        defaults={"sort_keys": "PyBool(FALSE)", "separators": "PyNone"},
    ),
}

# Logging methods: each returns None and writes only to log handlers, which no model reads.
LOG_METHODS = frozenset({"debug", "info", "warning", "warn", "error", "exception", "critical", "fatal"})
# Keywords logging.Logger's methods take; any other keyword makes the call raise TypeError.
STDLIB_LOG_KEYWORDS = frozenset({"exc_info", "stack_info", "stacklevel"})


def logger_kind(value: object) -> str | None:
    """Which logging library a module-level object is a logger of: "stdlib", "loguru", or None."""
    if isinstance(value, logging.Logger | logging.LoggerAdapter):
        return "stdlib"
    cls = type(value)
    if cls.__module__ == "loguru._logger" and cls.__qualname__ == "Logger":
        return "loguru"
    return None


def no_effect_methods(model_path: Path, value: object) -> frozenset[str]:
    """The methods a project declares free of effects on the class of value.

    Declared in the nearest pyproject.toml that has a [tool.tla-py.no-effect] table, mapping a class's
    module-qualified name to its methods: each call evaluates its arguments, returns None, raises nothing
    and writes nothing a checked function reads. tla-py trusts the declaration; it can't prove it.
    """
    cls = type(value)
    return _declarations(model_path.parent).get(f"{cls.__module__}.{cls.__qualname__}", frozenset())


def _declarations(directory: Path) -> dict[str, frozenset[str]]:
    for folder in [directory, *directory.parents]:
        pyproject = folder / "pyproject.toml"
        if pyproject.is_file():
            table = _no_effect_table(pyproject, pyproject.stat().st_mtime_ns)
            if table is not None:
                return table
    return {}


@functools.cache
def _no_effect_table(pyproject: Path, _modified: int) -> dict[str, frozenset[str]] | None:
    """A pyproject's [tool.tla-py.no-effect] table, read once per version of the file."""
    table = tomllib.loads(pyproject.read_text()).get("tool", {}).get("tla-py", {}).get("no-effect")
    return None if table is None else {name: frozenset(methods) for name, methods in table.items()}


def metric_kind(value: object) -> str | None:
    """The Prometheus client metric class of a module-level object: Counter, Gauge, Histogram, Summary or None."""
    cls = type(value)
    if cls.__module__ == "prometheus_client.metrics" and cls.__name__ in ("Counter", "Gauge", "Histogram", "Summary"):
        return cls.__name__
    return None


# Metric methods tla-py translates, by metric kind: their parameters.
METRIC_METHODS: dict[tuple[str | None, str], str] = {
    ("Counter", "inc"): "amount=",
    ("Gauge", "inc"): "amount=",
    ("Gauge", "dec"): "amount=",
    ("Gauge", "set"): "value",
    ("Histogram", "observe"): "amount",
    ("Summary", "observe"): "amount",
}
# What each method checks of its amount: a TLA+ expression that is an exception or a plain value.
METRIC_AMOUNT_CHECKS: dict[tuple[str | None, str], str] = {
    ("Counter", "inc"): (
        'LET below == Order("<", {amount}, PyInt(0)) IN IF IsExc(below) THEN below '
        'ELSE IF below.v THEN Err("ValueError", "Counters can only be incremented by non-negative amounts.") '
        "ELSE PyNone"
    ),
    **dict.fromkeys(
        [("Gauge", "inc"), ("Gauge", "dec"), ("Gauge", "set"), ("Histogram", "observe"), ("Summary", "observe")],
        'IF IsNum({amount}) THEN PyNone ELSE Gap("a metric amount that isn\'t an int")',
    ),
}

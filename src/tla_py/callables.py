"""Find the function a module-level name runs when it is called, through any decorator.

A decorator leaves one of four things behind, recognised by what it exposes, never by name:

- a plain function: called as is;
- a cache (exposes cache_clear and __wrapped__): its memory is state tla-py does not track
  and changes only how fast a pure call returns, so tla-py calls the function it caches;
- a wrapper function or callable object that declares the function it wraps (__wrapped__,
  set by functools.wraps / update_wrapper): its own code is real behaviour, so tla-py calls
  the wrapper; only an engine that runs the wrapper can check it;
- a holder object that is not called the way the function is (a LangChain tool, a task or
  command object), exposing the function as .func, .coroutine, .fn, .function, .callback or
  __func__: tla-py calls that function, and says that the holder's own call path is unchecked.
"""

import ast
import functools
import inspect
import textwrap
import types
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from tla_py.fingerprint import NOTHING, stored

HOLDER_ATTRIBUTES = ("func", "coroutine", "fn", "function", "callback", "__func__")


class CallKind(StrEnum):
    PLAIN = "plain"
    IDENTITY = "identity"
    CACHE = "cache"
    WRAPPER = "wrapper"
    HOLDER = "holder"
    PARTIAL = "partial"
    METHOD = "method"


@dataclass(frozen=True)
class Target:
    """What tla-py calls for one exported name."""

    call: Callable[..., object]
    definition: types.FunctionType
    note: str
    runs_definition_only: bool
    kind: CallKind = CallKind.PLAIN

    @property
    def is_async(self) -> bool:
        return inspect.iscoroutinefunction(self.call) or inspect.iscoroutinefunction(self.definition)


class NotAFunctionError(Exception):
    """An exported name that is not a function at all: a class, a constant, an imported name."""


def resolve(name: str, value: object, module: types.ModuleType) -> Target:
    """Return how to call an exported name, or raise NotAFunctionError saying what it is instead."""
    if isinstance(value, type):
        raise NotAFunctionError(f"{name} is a class, not a function")
    if isinstance(value, staticmethod | classmethod):
        value = value.__func__
    if isinstance(value, types.FunctionType) and not hasattr(value, "__wrapped__"):
        if value.__module__ != module.__name__:
            raise NotAFunctionError(f"{name} is imported from {value.__module__}, and is checked there")
        return Target(value, value, "", runs_definition_only=True)
    definition = _innermost(value)
    if definition is None:
        if callable(value):
            raise NotAFunctionError(f"{name} is a {type(value).__qualname__} object, not a function")
        raise NotAFunctionError(f"{name} is a value, not a function")
    if getattr(definition, "__module__", None) != module.__name__:
        raise NotAFunctionError(f"{name} wraps {definition.__qualname__} from {definition.__module__}")
    return _classify(value, definition)


def _classify(value: object, definition: types.FunctionType) -> Target:
    if hasattr(value, "cache_clear") and hasattr(value, "__wrapped__"):
        inner = _classify(value.__wrapped__, definition)  # type: ignore[attr-defined]
        return Target(
            inner.call,
            definition,
            f"cached by {_describe(value)}; tla-py calls the function it caches, so a stale cached "
            "result is not modelled" + (f"; {inner.note}" if inner.note else ""),
            inner.runs_definition_only,
            CallKind.CACHE if inner.kind in (CallKind.PLAIN, CallKind.IDENTITY) else inner.kind,
        )
    if value is definition:
        return Target(definition, definition, "", runs_definition_only=True)
    if isinstance(value, functools.partial):
        return Target(value, definition, f"a functools.partial of {definition.__qualname__}", False, CallKind.PARTIAL)
    if hasattr(value, "__wrapped__") and callable(value):
        wrapped = value.__wrapped__  # type: ignore[attr-defined]
        if _is_identity_wrapper(value):
            # Calling it is calling what it wraps: run the real wrapper, translate what it wraps.
            inner = _classify(wrapped, definition)
            return Target(
                inner.call if inner.kind is CallKind.CACHE else value,
                definition,
                inner.note,
                inner.runs_definition_only,
                CallKind.IDENTITY if inner.kind is CallKind.PLAIN else inner.kind,
            )
        return Target(
            value,
            definition,
            f"wrapped by {_describe(value)}; tla-py calls the wrapper, whose own code runs too",
            False,
            CallKind.WRAPPER,
        )
    held = _held(value)
    if held is None:
        raise NotAFunctionError(f"{type(value).__qualname__} exposes no function tla-py can call")
    holder_attribute, inner_value = held
    inner = _classify(inner_value, definition)
    return Target(
        inner.call,
        definition,
        f"held by a {type(value).__qualname__} object as .{holder_attribute}; tla-py calls that function, "
        "and the object's own way of calling it is not checked" + (f"; {inner.note}" if inner.note else ""),
        inner.runs_definition_only,
        CallKind.HOLDER,
    )


def _innermost(value: object, depth: int = 0) -> types.FunctionType | None:
    """Follow __wrapped__ and holder attributes down to the def that runs."""
    if depth > 20:
        return None
    if isinstance(value, staticmethod | classmethod):
        value = value.__func__
    if (wrapped := stored(value, "__wrapped__")) is not NOTHING:
        return _innermost(wrapped, depth + 1)
    if isinstance(value, types.FunctionType):
        return value
    if isinstance(value, functools.partial):
        return _innermost(value.func, depth + 1)
    held = _held(value)
    return _innermost(held[1], depth + 1) if held else None


def _held(value: object) -> tuple[str, object] | None:
    """The holder attribute and the function an object holds, or None when it holds none."""
    for attribute in HOLDER_ATTRIBUTES:
        inner = stored(value, attribute)
        if inner is not NOTHING and callable(inner):
            return attribute, inner
    return None


def _is_identity_wrapper(value: object) -> bool:
    """True when a wrapper's body is only `return wrapped(*args, **kwargs)` (awaited or not)."""
    try:
        # The wrapper's own code: getsource on the function itself would follow __wrapped__.
        source = textwrap.dedent(inspect.getsource(value.__code__))  # type: ignore[attr-defined]
    except (AttributeError, OSError, TypeError):
        return False
    tree = ast.parse(source)
    function = tree.body[0] if tree.body else None
    if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
        return False
    arguments = function.args
    if not (arguments.vararg and arguments.kwarg) or arguments.args or arguments.kwonlyargs:
        return False
    body = [statement for statement in function.body if not is_docstring(statement)]
    if len(body) != 1 or not isinstance(body[0], ast.Return) or body[0].value is None:
        return False
    call = body[0].value.value if isinstance(body[0].value, ast.Await) else body[0].value
    return (
        isinstance(call, ast.Call)
        and isinstance(call.func, ast.Name)
        and _closure_value(value, call.func.id) is getattr(value, "__wrapped__", None)
        and len(call.args) == 1
        and isinstance(call.args[0], ast.Starred)
        and isinstance(call.args[0].value, ast.Name)
        and call.args[0].value.id == arguments.vararg.arg
        and len(call.keywords) == 1
        and call.keywords[0].arg is None
        and isinstance(call.keywords[0].value, ast.Name)
        and call.keywords[0].value.id == arguments.kwarg.arg
    )


def _closure_value(function: object, name: str) -> object:
    """The value a function's closure holds for a free variable, or None."""
    code = getattr(function, "__code__", None)
    closure = getattr(function, "__closure__", None) or ()
    if code is None or name not in code.co_freevars:
        return None
    return closure[code.co_freevars.index(name)].cell_contents


def is_docstring(statement: ast.stmt) -> bool:
    return (
        isinstance(statement, ast.Expr)
        and isinstance(statement.value, ast.Constant)
        and isinstance(statement.value.value, str)
    )


def _describe(value: object) -> str:
    if isinstance(value, types.FunctionType):
        # functools.wraps copies the wrapped function's names onto the wrapper; its code keeps its own.
        return f"the function {value.__globals__.get('__name__', '?')}.{value.__code__.co_qualname}"
    return f"a {type(value).__module__}.{type(value).__qualname__} object"

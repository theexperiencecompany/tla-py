"""Bring the pure-Python functions a model calls from other modules into the translation.

A call from the model to a function defined in another module (the standard library, site-packages) is
translated by translating that function's own source, and the functions it calls in turn, with the same
rules as the model's code. Each such function is grafted into the model's namespace under a name of its
own, and its references to its module's globals are renamed to grafted names too, so every later step of
the translator resolves them as it resolves the model's names. A function implemented in C, or one that
reads a global it can't see or changes one, stops the translation with the reason.
"""

import ast
import builtins
import inspect
import re
import textwrap
import types
from collections.abc import Callable

from tla_py.errors import TranslationError

PREFIX = "__tlapy_"
# Grafted names, mapped back to what the code under check calls them, for messages.
SAFE = re.compile(r"[^A-Za-z0-9_]")
GRAFTED = re.compile(PREFIX + r"\w+")


class Grafter:
    """Grafts other modules' functions, and the globals they read, into the model module's namespace."""

    def __init__(self, module: types.ModuleType, is_modeled: Callable[[object], bool]) -> None:
        self.module = module
        self.is_modeled = is_modeled
        self.grafted: dict[int, str] = {}
        self.nodes: dict[str, ast.FunctionDef] = {}
        self.origins: dict[str, str] = {}
        # Grafted functions translated as a stop, by grafted name: the reason.
        self.refusals: dict[str, str] = {}

    def is_foreign_function(self, value: object) -> bool:
        """A pure-Python function from another module that no built-in model covers."""
        value = uncached(value)
        return (
            isinstance(value, types.FunctionType)
            and value.__module__ != self.module.__name__
            # asyncio.sleep and the rest of the event loop are scheduling, which the async lowering models.
            and not inspect.iscoroutinefunction(value)
            and not (value.__module__ or "").startswith("asyncio")
            and not self.is_modeled(value)
        )

    def rewrite_calls(self, node: ast.FunctionDef | ast.AsyncFunctionDef, namespace: dict[str, object]) -> None:
        """Point the model function's calls to foreign functions at their grafted names, in place."""
        for call in [sub for sub in ast.walk(node) if isinstance(sub, ast.Call)]:
            target = _resolve(call.func, namespace)
            if self.is_foreign_function(target):
                name = self.graft(uncached(target))  # type: ignore[arg-type]
                call.func = ast.copy_location(ast.Name(id=name, ctx=ast.Load()), call.func)

    def graft(self, function: types.FunctionType) -> str:
        """The grafted name of a foreign function, grafting it and what it reads the first time."""
        if id(function) in self.grafted:
            return self.grafted[id(function)]
        qualified = f"{function.__module__}.{function.__qualname__}"
        name = PREFIX + SAFE.sub("_", qualified)
        self.grafted[id(function)] = name
        self.origins[name] = qualified
        setattr(self.module, name, function)
        try:
            source = textwrap.dedent(inspect.getsource(function))
        except (OSError, TypeError) as error:
            raise TranslationError(f"tla-py can't read the source of {qualified}") from error
        tree = ast.parse(source)
        node = tree.body[0]
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) or node.name != function.__name__:
            raise TranslationError(f"tla-py can't find the def of {qualified} in its source")
        ast.increment_lineno(tree, function.__code__.co_firstlineno - node.lineno)
        node.name = name
        node.decorator_list = []
        self.nodes[name] = node  # type: ignore[assignment]
        refusal = _refusal(node, function)
        if refusal:
            # Translated as a stop where a call reaches it, so code calling it on one branch still translates.
            self.refusals[name] = f"in {qualified}: {refusal}"
            node.body = [ast.copy_location(ast.Pass(), node)]
            return name
        self.rewrite_calls(node, function.__globals__)
        unreadable = self._rename_globals(node, function)
        if unreadable:
            self.refusals[name] = f"in {qualified}: {unreadable}"
            node.body = [ast.copy_location(ast.Pass(), node)]
        return name

    def _rename_globals(self, node: ast.FunctionDef | ast.AsyncFunctionDef, function: types.FunctionType) -> str:
        """Rename each global the function reads to a grafted name: a function to its graft, any other value
        to an alias in the model's namespace. A builtin stays as it is. The reason it can't, or ""."""
        local = _local_names(node)
        namespace = function.__globals__
        for sub in ast.walk(node):
            if not (isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Load)) or sub.id in local:
                continue
            if sub.id.startswith(PREFIX):
                continue  # a call already pointed at its graft
            if sub.id not in namespace:
                if not hasattr(builtins, sub.id):
                    return f"it reads {sub.id}, which its module doesn't define (an import inside the function?)"
                continue
            value = namespace[sub.id]
            if self.is_foreign_function(value):
                sub.id = self.graft(value)  # type: ignore[arg-type]
                continue
            alias = PREFIX + SAFE.sub("_", f"{function.__module__}.{sub.id}")
            setattr(self.module, alias, value)
            sub.id = alias
        return ""

    def origin(self, name: str) -> str:
        return self.origins.get(name, name)

    def plain(self, text: str) -> str:
        """A message with each grafted name put back as the code names it."""
        return GRAFTED.sub(lambda match: self.origins.get(match.group(0), match.group(0)), text)


def uncached(value: object) -> object:
    """The function behind a functools cache: the cache changes only how fast a pure call returns."""
    while hasattr(value, "cache_clear") and hasattr(value, "__wrapped__"):
        value = value.__wrapped__  # type: ignore[attr-defined]
    return value


def _refusal(node: ast.FunctionDef | ast.AsyncFunctionDef, function: types.FunctionType) -> str:
    """Why a library function can't be translated from its source, or ""."""
    if "<locals>" in function.__qualname__ or function.__closure__:
        return "it is a nested function or closes over variables"
    if any(isinstance(sub, ast.Global | ast.Nonlocal) for sub in ast.walk(node)):
        return "it changes a module global"
    if any(isinstance(sub, ast.Yield | ast.YieldFrom) for sub in ast.walk(node)):
        return "it is a generator"
    if function.__code__.co_flags & inspect.CO_COROUTINE:
        return "it is async"
    return ""


def _resolve(node: ast.expr, namespace: dict[str, object]) -> object:
    """The object a name or a dotted path through modules and classes names, or None."""
    if isinstance(node, ast.Name):
        return namespace.get(node.id, getattr(builtins, node.id, None))
    if isinstance(node, ast.Attribute):
        owner = _resolve(node.value, namespace)
        if isinstance(owner, types.ModuleType | type):
            return getattr(owner, node.attr, None)
    return None


def _local_names(node: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    """Parameters and every name the function binds: those are never globals."""
    arguments = node.args
    names = {argument.arg for argument in [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]}
    names |= {argument.arg for argument in (arguments.vararg, arguments.kwarg) if argument}
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store | ast.Del):
            names.add(sub.id)
        elif (isinstance(sub, ast.ExceptHandler) and sub.name) or (
            isinstance(sub, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) and sub is not node
        ):
            names.add(sub.name)
        elif isinstance(sub, ast.arg):
            names.add(sub.arg)
    return names

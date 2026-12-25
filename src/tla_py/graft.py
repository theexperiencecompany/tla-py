"""Bring the pure-Python functions a model calls from other modules into the translation.

A call from the model to a function defined in another module (the standard library, site-packages) is
translated by translating that function's own source, and the functions it calls in turn, with the same
rules as the model's code. Each such function is grafted into the model's namespace under a name of its
own, and its references to its module's globals are renamed to grafted names too, so every later step of
the translator resolves them as it resolves the model's names. A function implemented in C is translated
from the pure-Python version its module falls back to when the C one can't be imported (posixpath.normpath);
one with no such version, or one that reads a global it can't see or changes one, stops the translation
with the reason.
"""

import ast
import builtins
import copy
import enum
import functools
import inspect
import linecache
import re
import sys
import textwrap
import types
from collections.abc import Callable, Iterable

from tla_py.callables import is_docstring
from tla_py.fingerprint import HEAP_TYPE
from tla_py.toplevel import module_statements

PREFIX = "__tlapy_"
# Grafted names, mapped back to what the code under check calls them, for messages.
SAFE = re.compile(r"[^A-Za-z0-9_]")
GRAFTED = re.compile(PREFIX + r"\w+")


class Grafter:
    """Grafts other modules' functions, and the globals they read, into the model module's namespace."""

    def __init__(
        self, module: types.ModuleType, is_modeled: Callable[[object], bool], exceptions: Iterable[str] = ()
    ) -> None:
        self.module = module
        self.is_modeled = is_modeled
        self.grafted: dict[int, str] = {}
        self.nodes: dict[str, ast.FunctionDef] = {}
        self.origins: dict[str, str] = {}
        # Grafted functions translated as a stop, by grafted name: the reason.
        self.refusals: dict[str, str] = {}
        # C functions by id, each kept alive beside the pure-Python version it falls back to, if any.
        self.fallbacks: dict[int, tuple[object, types.FunctionType | None]] = {}
        # Classes from other modules, by grafted name: their class statements, which join the model's tree.
        self.classes: dict[str, ast.ClassDef] = {}
        self.class_names: dict[type, str] = {}
        # Exception classes from other modules, by the name exceptions carry in TLA+: their base's name.
        self.exceptions: dict[str, str] = {}
        self.exception_names: dict[type, str] = {}
        self.taken_exception_names = set(exceptions)
        # Methods of grafted classes tla-py can't translate, by (grafted class name, method name): the reason.
        self.method_refusals: dict[tuple[str, str], str] = {}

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

    def is_foreign_class(self, value: object) -> bool:
        """A class defined in Python in another module: its instances are objects, its methods translated."""
        return (
            isinstance(value, type)
            and value.__module__ not in (self.module.__name__, "builtins")
            and not issubclass(value, BaseException | enum.Enum)
            and not self.is_modeled(value)
            # A class statement made it (a heap type), and its module's source holds that statement.
            and bool(value.__flags__ & HEAP_TYPE)
            and _class_def(value) is not None
        )

    def rewrite_calls(self, node: ast.FunctionDef | ast.AsyncFunctionDef, namespace: dict[str, object]) -> None:
        """Point the model function's calls to foreign functions and classes at their grafted names, in place."""
        for call in [sub for sub in ast.walk(node) if isinstance(sub, ast.Call)]:
            target = _resolve(call.func, namespace)
            if isinstance(target, types.BuiltinFunctionType) and not self.is_modeled(target):
                target = self._fallback(call.func, namespace, target) or target
            if self.is_foreign_function(target):
                name = self.graft(uncached(target))  # type: ignore[arg-type]
                call.func = ast.copy_location(ast.Name(id=name, ctx=ast.Load()), call.func)
            elif self.is_foreign_class(target):
                name = self.graft_class(target)  # type: ignore[arg-type]
                call.func = ast.copy_location(ast.Name(id=name, ctx=ast.Load()), call.func)
            elif (name := self.exception_name(target)) is not None:
                call.func = ast.copy_location(ast.Name(id=name, ctx=ast.Load()), call.func)

    def exception_name(self, value: object) -> str | None:
        """The name exceptions of a library exception class carry, registering it and its bases; None when
        value isn't one tla-py translates (a class with a body of its own, or more than one base)."""
        if not isinstance(value, type):
            return None
        if value in self.exception_names:
            return self.exception_names[value]
        if not (
            issubclass(value, BaseException)
            and value.__module__ not in (self.module.__name__, "builtins")
            and len(value.__bases__) == 1
            and (node := _class_def(value)) is not None
            and all(isinstance(item, ast.Pass) or is_docstring(item) for item in node.body)
        ):
            return None
        [base] = value.__bases__
        base_name = base.__name__ if getattr(builtins, base.__name__, None) is base else self.exception_name(base)
        if base_name is None:
            return None
        name = value.__name__
        if name in self.taken_exception_names:
            name = PREFIX + SAFE.sub("_", f"{value.__module__}.{value.__qualname__}")
            self.origins[name] = f"{value.__module__}.{value.__qualname__}"
        self.taken_exception_names.add(name)
        self.exception_names[value] = name
        self.exceptions[name] = base_name
        return name

    def graft_class(self, cls: type) -> str:
        """The grafted name of a class from another module, grafting its class statement, bases and methods.

        Each method's globals are renamed as a grafted function's are; a method tla-py can't translate is
        kept as a library method, so a call to it stops the check where it runs.
        """
        if cls in self.class_names:
            return self.class_names[cls]
        qualified = f"{cls.__module__}.{cls.__qualname__}"
        name = PREFIX + SAFE.sub("_", qualified)
        self.class_names[cls] = name
        self.origins[name] = qualified
        setattr(self.module, name, cls)
        node = copy.deepcopy(_class_def(cls))
        node.name = name
        node.decorator_list = []
        namespace = vars(sys.modules[cls.__module__])
        for base in cls.__bases__:
            if self.is_foreign_class(base):
                self.graft_class(base)
        # Classes reads a class's bases from the class itself; the statement names only the grafted ones.
        node.bases = [
            ast.copy_location(ast.Name(id=self.class_names[base], ctx=ast.Load()), node)
            for base in cls.__bases__
            if base in self.class_names
        ]
        node.keywords = []
        for method in node.body:
            if not isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            refusal = _method_refusal(method)
            if not refusal:
                self.rewrite_calls(method, namespace)
                refusal = self._rename_globals(method, namespace, cls.__module__)
            if refusal:
                self.method_refusals[(name, method.name)] = f"in {qualified}.{method.name}: {refusal}"
        self.classes[name] = node
        return name

    def _fallback(self, func: ast.expr, namespace: dict[str, object], target: object) -> types.FunctionType | None:
        """The pure-Python version of a C function a call names, compiled once per function."""
        if id(target) not in self.fallbacks:
            home = self.module if namespace is vars(self.module) else sys.modules.get(str(namespace.get("__name__")))
            self.fallbacks[id(target)] = (target, _pure_fallback(func, namespace, home, target))
        return self.fallbacks[id(target)][1]

    def graft(self, function: types.FunctionType) -> str:
        """The grafted name of a foreign function, grafting it and what it reads the first time."""
        if id(function) in self.grafted:
            return self.grafted[id(function)]
        qualified = f"{function.__module__}.{function.__qualname__}"
        name = PREFIX + SAFE.sub("_", qualified)
        self.grafted[id(function)] = name
        self.origins[name] = qualified
        setattr(self.module, name, function)
        source = _source(function)
        tree = ast.parse(source) if source is not None else None
        node = tree.body[0] if tree is not None else None
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) or node.name != function.__name__:
            # Translated as a stop where a call reaches it, like any library function tla-py can't translate.
            self.refusals[name] = f"tla-py can't read the source of {qualified}"
            self.nodes[name] = _stand_in(name, function)
            return name
        ast.increment_lineno(tree, function.__code__.co_firstlineno - node.lineno)  # type: ignore[arg-type]
        node.name = name
        node.decorator_list = []
        self.nodes[name] = node  # type: ignore[assignment]
        _localise_lazy_globals(node, function)
        refusal = _refusal(node, function)
        if refusal:
            # Translated as a stop where a call reaches it, so code calling it on one branch still translates.
            self.refusals[name] = f"in {qualified}: {refusal}"
            node.body = [ast.copy_location(ast.Pass(), node)]
            return name
        self.rewrite_calls(node, function.__globals__)
        unreadable = self._rename_globals(node, function.__globals__, function.__module__)
        if unreadable:
            self.refusals[name] = f"in {qualified}: {unreadable}"
            node.body = [ast.copy_location(ast.Pass(), node)]
        return name

    def _rename_globals(
        self, node: ast.FunctionDef | ast.AsyncFunctionDef, namespace: dict[str, object], module: str
    ) -> str:
        """Rename each global a function reads to a grafted name: a function or class to its graft, any other
        value to an alias in the model's namespace. A builtin stays as it is. The reason it can't, or ""."""
        # Nothing reads these while it runs, so a class only they name is none of the model's objects.
        node.returns = None
        for parameter in ast.walk(node.args):
            if isinstance(parameter, ast.arg):
                parameter.annotation = None
        local = _local_names(node)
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
            if self.is_foreign_class(value):
                sub.id = self.graft_class(value)  # type: ignore[arg-type]
                continue
            if (name := self.exception_name(value)) is not None:
                sub.id = name
                continue
            alias = PREFIX + SAFE.sub("_", f"{module}.{sub.id}")
            self.origins[alias] = f"{module}.{sub.id}"
            setattr(self.module, alias, value)
            sub.id = alias
        return ""

    def origin(self, name: str) -> str:
        return self.origins.get(name, name)

    def plain(self, text: str) -> str:
        """A message with each grafted name put back as the code names it."""
        return GRAFTED.sub(lambda match: self.origins.get(match.group(0), match.group(0)), text)


def _source(function: types.FunctionType) -> str | None:
    """A function's dedented source; for a frozen standard module (posixpath), read from the module's file."""
    try:
        return textwrap.dedent(inspect.getsource(function))
    except (OSError, TypeError):
        pass
    module = sys.modules.get(function.__module__)
    file = getattr(module, "__file__", None)
    if not function.__code__.co_filename.startswith("<frozen ") or not file:
        return None
    lines = linecache.getlines(file)[function.__code__.co_firstlineno - 1 :]
    return textwrap.dedent("".join(inspect.getblock(lines))) if lines else None


def uncached(value: object) -> object:
    """The function behind a functools cache: the cache changes only how fast a pure call returns."""
    while hasattr(value, "cache_clear") and hasattr(value, "__wrapped__"):
        value = value.__wrapped__  # type: ignore[attr-defined]
    return value


def _stand_in(name: str, function: types.FunctionType) -> ast.FunctionDef:
    """A def with the function's parameters and no body, for a library function whose source can't be read."""
    code = function.__code__
    parameters = [*code.co_varnames[: code.co_argcount], "*args", "**kwargs"]
    node = ast.parse(f"def {name}({', '.join(parameters)}): pass").body[0]
    return ast.increment_lineno(node, code.co_firstlineno - 1)  # type: ignore[return-value]


def _module_tree(name: str) -> ast.Module | None:
    """The parsed source of a loaded module, or None when it has none (a C module)."""
    module = sys.modules.get(name)
    file = getattr(module, "__file__", None)
    if module is None or not file or not file.endswith(".py"):
        return None
    return _parsed(file)


@functools.cache
def _parsed(file: str) -> ast.Module | None:
    try:
        return ast.parse("".join(linecache.getlines(file)), filename=file)
    except SyntaxError:
        return None


def _class_def(cls: type) -> ast.ClassDef | None:
    """The top-level class statement a class came from, in its module's source."""
    tree = _module_tree(cls.__module__)
    if tree is None or "." in cls.__qualname__:
        return None
    candidates = [
        node for node in module_statements(tree) if isinstance(node, ast.ClassDef) and node.name == cls.__name__
    ]
    return candidates[-1] if candidates else None


def _method_refusal(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    """Why a library class's method can't be translated from its source, or ""."""
    if any(isinstance(sub, ast.Global | ast.Nonlocal) for sub in ast.walk(node)):
        return "it changes a module global"
    if isinstance(node, ast.AsyncFunctionDef):
        return "it is async"
    return ""


def _localise_lazy_globals(node: ast.FunctionDef | ast.AsyncFunctionDef, function: types.FunctionType) -> None:
    """A module global a function only fills in when it is None, as a cache, becomes a local of the call.

    global G; if G is None: G = <expression> computes the same G on every call when the expression only reads
    the module's constants, so computing it afresh in a local changes no result: only the cache is dropped.
    The module must write G nowhere else, and bind it at module level only to None.
    """
    lazy = {name for sub in ast.walk(node) if isinstance(sub, ast.Global) for name in sub.names}
    tree = _module_tree(function.__module__)
    if not lazy or tree is None:
        return
    lazy = {name for name in lazy if _only_filled_when_none(tree, name)}
    if not lazy:
        return
    for sub in ast.walk(node):
        if isinstance(sub, ast.Global):
            sub.names = [name for name in sub.names if name not in lazy]
    node.body = [
        statement for statement in node.body if not (isinstance(statement, ast.Global) and not statement.names)
    ]
    starts = [
        ast.copy_location(ast.Assign(targets=[ast.Name(id=name, ctx=ast.Store())], value=ast.Constant(None)), node)
        for name in sorted(lazy)
    ]
    node.body = [*starts, *node.body]
    ast.fix_missing_locations(node)


def _only_filled_when_none(tree: ast.Module, name: str) -> bool:
    """Does the module bind name only to None at its top level, and assign it only under `if name is None:`?"""
    guarded: set[int] = set()
    for sub in ast.walk(tree):
        if (
            isinstance(sub, ast.If)
            and isinstance(sub.test, ast.Compare)
            and isinstance(sub.test.left, ast.Name)
            and sub.test.left.id == name
            and isinstance(sub.test.ops[0], ast.Is)
            and isinstance(sub.test.comparators[0], ast.Constant)
            and sub.test.comparators[0].value is None
            and not sub.orelse
        ):
            guarded |= {
                id(target)
                for statement in sub.body
                if isinstance(statement, ast.Assign)
                for target in statement.targets
            }
    for statement in tree.body:
        if isinstance(statement, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == name for t in statement.targets
        ):
            if not (isinstance(statement.value, ast.Constant) and statement.value.value is None):
                return False
            guarded |= {id(target) for target in statement.targets}
    stores = [
        sub
        for sub in ast.walk(tree)
        if isinstance(sub, ast.Name) and sub.id == name and isinstance(sub.ctx, ast.Store | ast.Del)
    ]
    return bool(stores) and all(id(store) in guarded for store in stores)


def _refusal(node: ast.FunctionDef | ast.AsyncFunctionDef, function: types.FunctionType) -> str:
    """Why a library function can't be translated from its source, or ""."""
    if "<locals>" in function.__qualname__ or function.__closure__:
        return "it is a nested function or closes over variables"
    if any(isinstance(sub, ast.Global | ast.Nonlocal) for sub in ast.walk(node)):
        return "it changes a module global"
    if function.__code__.co_flags & inspect.CO_COROUTINE:
        return "it is async"
    return ""


def _pure_fallback(
    func: ast.expr, namespace: dict[str, object], home: types.ModuleType | None, target: object
) -> types.FunctionType | None:
    """The pure-Python def a module falls back to when the C function a call names fails to import, or None.

    The pattern is the standard library's: try: from posix import _path_normpath as normpath, then
    except ImportError: def normpath(path): .... A name the calling module imported from another module
    is followed there.
    """
    if isinstance(func, ast.Name):
        name = func.id
    elif isinstance(func, ast.Attribute) and isinstance(owner := _resolve(func.value, namespace), types.ModuleType):
        home, name = owner, func.attr
    else:
        return None
    seen: set[str] = set()
    while home is not None and home.__name__ not in seen and getattr(home, name, None) is target:
        seen.add(home.__name__)
        try:
            tree = ast.parse(inspect.getsource(home))
        except (OSError, TypeError, SyntaxError):
            return None
        fallback = _fallback_def(tree, name)
        if fallback is not None:
            return _compiled(fallback, home)
        source = _imported_from(tree, name)
        if source is None:
            return None
        home, name = sys.modules.get(source[0]), source[1]
    return None


def _compiled(node: ast.FunctionDef, home: types.ModuleType) -> types.FunctionType | None:
    """The function a module-level def compiles to, over the module's globals; None when a default isn't a literal."""
    try:
        positional = tuple(ast.literal_eval(default) for default in node.args.defaults)
        keyword = {
            argument.arg: ast.literal_eval(default)
            for argument, default in zip(node.args.kwonlyargs, node.args.kw_defaults, strict=True)
            if default is not None
        }
    except ValueError:
        return None
    module = compile(ast.Module(body=[node], type_ignores=[]), inspect.getsourcefile(home) or "", "exec")
    code = next(const for const in module.co_consts if isinstance(const, types.CodeType) and const.co_name == node.name)
    function = types.FunctionType(code, vars(home), node.name, positional or None)
    function.__kwdefaults__ = keyword or None
    return function


def _fallback_def(tree: ast.Module, name: str) -> ast.FunctionDef | None:
    """def name in the except ImportError arm of a module-level try whose body imports name."""
    for statement in tree.body:
        if not isinstance(statement, ast.Try) or not any(_binds(sub, name) for sub in statement.body):
            continue
        for handler in statement.handlers:
            caught = handler.type
            names = caught.elts if isinstance(caught, ast.Tuple) else [caught]
            if not any(isinstance(n, ast.Name) and n.id in ("ImportError", "ModuleNotFoundError") for n in names):
                continue
            for sub in handler.body:
                if isinstance(sub, ast.FunctionDef) and sub.name == name:
                    return sub
    return None


def _binds(statement: ast.stmt, name: str) -> bool:
    return isinstance(statement, ast.ImportFrom) and any(
        (alias.asname or alias.name) == name for alias in statement.names
    )


def _imported_from(tree: ast.Module, name: str) -> tuple[str, str] | None:
    """The module and name a module-level from-import binds name to, or None."""
    for statement in tree.body:
        if isinstance(statement, ast.ImportFrom) and statement.level == 0 and statement.module:
            for alias in statement.names:
                if (alias.asname or alias.name) == name:
                    return statement.module, alias.name
    return None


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

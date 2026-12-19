"""Read a Python file as a model: its state, its actions and its properties."""

import ast
import copy
import importlib.util
import inspect
import itertools
import math
import re
import sys
import types
import typing
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from tla_py.callables import NotAFunctionError, Target, resolve
from tla_py.domains import KEYWORD_NAMES, MAX_VALUES, UnlistableTypeError, list_values
from tla_py.effects import BUILTIN_MUTATORS, find_effects
from tla_py.fingerprint import UnsupportedValueError, fingerprint
from tla_py.properties import DeclarationError, Declarations, read_declarations
from tla_py.realcode import environment_of
from tla_py.toplevel import live_definitions

State = dict[str, object]


class ModelError(Exception):
    """The file can't be read as a model."""


@dataclass(frozen=True)
class Action:
    """A function that may change state, with every argument list to call it with.

    An argument list holds one value per parameter in signature order; kinds says how each
    is passed: positionally, by name, spread as *args (a tuple) or as **kwargs (a dict).
    """

    name: str
    function: Callable[..., object]
    argument_lists: tuple[tuple[object, ...], ...]
    kinds: tuple[tuple[str, inspect._ParameterKind], ...] = ()
    is_async: bool = False
    domains: tuple[tuple[object, ...], ...] = ()

    def _split(self, arguments: tuple[object, ...]) -> tuple[list[object], dict[str, object]]:
        positional: list[object] = []
        keywords: dict[str, object] = {}
        for (name, kind), value in zip(self.kinds, arguments, strict=True):
            if kind is inspect.Parameter.VAR_POSITIONAL:
                positional.extend(value)  # type: ignore[call-overload]
            elif kind is inspect.Parameter.VAR_KEYWORD:
                keywords.update(value)  # type: ignore[call-overload]
            elif kind is inspect.Parameter.KEYWORD_ONLY:
                keywords[name] = value
            else:
                positional.append(value)
        return positional, keywords

    def call(self, arguments: tuple[object, ...]) -> object:
        """Call the function with a copy of one argument list, so a call that changes an argument changes no other."""
        positional, keywords = self._split(copy.deepcopy(arguments))
        return self.function(*positional, **keywords)

    def label(self, arguments: tuple[object, ...]) -> str:
        positional, keywords = self._split(arguments)
        shown = [repr(value) for value in positional] + [f"{name}={value!r}" for name, value in keywords.items()]
        return f"{self.name}({', '.join(shown)})"


@dataclass(frozen=True)
class Property:
    """A zero-argument function that writes no state: an invariant or a check."""

    name: str
    function: Callable[[], object]


@dataclass(frozen=True)
class Model:
    """A loaded module and the parts of it the checker drives."""

    module: types.ModuleType
    path: Path
    state_names: tuple[str, ...]
    shown_names: tuple[str, ...]
    initial_states: tuple[State, ...]
    actions: tuple[Action, ...]
    properties: tuple[Property, ...]
    skipped: tuple[tuple[str, str], ...]
    not_functions: tuple[tuple[str, str], ...]
    notes: dict[str, tuple[str, ...]]
    targets: dict[str, Target]
    untracked: tuple[tuple[str, str], ...]
    raise_lines: frozenset[int]
    writes: dict[str, frozenset[str]]
    declarations: Declarations = field(default_factory=Declarations)

    @property
    def is_async(self) -> bool:
        """True when some action starts an async call, so states hold tasks in flight."""
        return any(action.is_async for action in self.actions)

    def restore(self, state: State) -> None:
        """Bind the module's globals to a fresh copy of the state."""
        for name, value in copy.deepcopy(state).items():
            setattr(self.module, name, value)

    def snapshot(self) -> State:
        """Read the state; restore() copies before the next call, so no copy here."""
        return {name: getattr(self.module, name) for name in self.state_names}


def load_model(path: Path) -> Model:
    """Import the file and classify every top-level name in it."""
    # Tracebacks name the absolute path; telling the model's own raise apart depends on matching it.
    path = path.resolve()
    source = path.read_text()
    tree = ast.parse(source, filename=str(path))
    module = _import(path)

    statements = live_definitions(tree, module)
    function_nodes = _function_nodes(statements)
    unset_hints = _unset_hints(statements, module)
    declared = environment_of(module)
    data_names = [
        name
        for name in _assigned_names(statements)
        if hasattr(module, name)
        if name not in function_nodes
        and _is_data(getattr(module, name, None))
        and not (declared is not None and declared.owns(getattr(module, name)))
    ]
    untracked = {name: reason for name in data_names if (reason := _untrackable(getattr(module, name)))}
    state_names = tuple(name for name in data_names if name not in untracked) + tuple(unset_hints)
    writes = _writes(function_nodes, frozenset(state_names), BUILTIN_MUTATORS | _object_mutators(statements))
    written = frozenset(name for names in writes.values() for name in names)

    try:
        declarations = read_declarations(module, function_nodes, writes)
    except DeclarationError as error:
        raise ModelError(str(error)) from error
    exported = getattr(module, "__all__", None) or [name for name in function_nodes if not name.startswith("_")]
    actions: list[Action] = []
    properties: list[Property] = []
    skipped: list[tuple[str, str]] = []
    not_functions: list[tuple[str, str]] = []
    notes: dict[str, tuple[str, ...]] = {}
    targets: dict[str, Target] = {}
    for name in exported:
        if name in declarations.names:
            continue
        try:
            target = resolve(name, getattr(module, name), module)
        except NotAFunctionError as error:
            not_functions.append((name, str(error)))
            continue
        targets[name] = target
        parameters = inspect.signature(target.call).parameters
        if not parameters and not writes.get(name) and not target.is_async:
            properties.append(Property(name, target.call))
            if target.note:
                notes[name] = (target.note,)
            continue
        found: list[str] = [target.note] if target.note else []
        try:
            domains = _parameter_domains(target, parameters, found)
        except UnlistableTypeError as error:
            skipped.append((name, str(error)))
            continue
        if found:
            notes[name] = tuple(found)
        kinds = tuple((parameter.name, parameter.kind) for parameter in parameters.values())
        actions.append(
            Action(name, target.call, tuple(itertools.product(*domains)), kinds, target.is_async, tuple(domains))
        )
    action_names = {action.name for action in actions}
    for name in declarations.fairness:
        if name not in action_names:
            raise ModelError(f"{name} is declared fair, but it is no action tla-py calls")

    # One deepcopy of all state keeps two names that hold one object holding one object.
    base = copy.deepcopy({name: getattr(module, name) for name in state_names if name not in unset_hints})
    unset_values = [list_values(hint) for hint in unset_hints.values()]
    initial_states = tuple(
        {**base, **dict(zip(unset_hints, combination, strict=True))} for combination in itertools.product(*unset_values)
    )
    shown = tuple(name for name in state_names if name in written or name in unset_hints) or state_names
    raise_lines = frozenset(
        line
        for node in ast.walk(tree)
        if isinstance(node, ast.Raise)
        for line in range(node.lineno, (node.end_lineno or node.lineno) + 1)
    )
    return Model(
        module=module,
        path=path,
        state_names=state_names,
        shown_names=shown,
        initial_states=initial_states,
        actions=tuple(actions),
        properties=tuple(properties),
        skipped=tuple(skipped),
        not_functions=tuple(not_functions),
        notes=notes,
        targets=targets,
        untracked=tuple(untracked.items()),
        raise_lines=raise_lines,
        writes=writes,
        declarations=declarations,
    )


def _import(path: Path) -> types.ModuleType:
    package_root = _package_root(path)
    if package_root != path.parent:
        # Inside a package: import it by its dotted name so relative imports resolve.
        if str(package_root) not in sys.path:
            sys.path.insert(0, str(package_root))
        dotted = ".".join(path.relative_to(package_root).with_suffix("").parts)
        return importlib.import_module(dotted)
    name = f"tla_py_model_{path.stem}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ModelError(f"can't import {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _package_root(path: Path) -> Path:
    """Return the first directory above the file that is not a package."""
    root = path.parent
    while (root / "__init__.py").exists():
        root = root.parent
    return root


def _assigned_names(statements: list[ast.stmt]) -> list[str]:
    names: list[str] = []
    for statement in statements:
        targets = (
            statement.targets
            if isinstance(statement, ast.Assign)
            else [statement.target]
            if isinstance(statement, ast.AnnAssign) and statement.value
            else []
        )
        for target in targets:
            for node in ast.walk(target):
                if isinstance(node, ast.Name) and node.id not in names and not node.id.startswith("__"):
                    names.append(node.id)
    return names


def _is_data(value: object) -> bool:
    # A compiled pattern never changes: code reads it as a constant, like a module or a function.
    return not (
        callable(value)
        or isinstance(value, types.ModuleType | re.Pattern)
        or typing.get_origin(value) is not None
        or type(value).__module__ == "typing"
    )


def _untrackable(value: object) -> str:
    """Return why tla-py can't copy and compare a value across states, or an empty string."""
    try:
        fingerprint(copy.deepcopy(value))
    except (UnsupportedValueError, TypeError) as error:
        return str(error)
    return ""


def _unset_hints(statements: list[ast.stmt], module: types.ModuleType) -> dict[str, object]:
    """Return the hints of top-level names declared with a type and no value."""
    names = [
        statement.target.id
        for statement in statements
        if isinstance(statement, ast.AnnAssign) and statement.value is None and isinstance(statement.target, ast.Name)
    ]
    if not names:
        return {}
    hints = typing.get_type_hints(module, include_extras=True)
    return {name: hints[name] for name in names}


def _function_nodes(statements: list[ast.stmt]) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda]:
    nodes: dict[str, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda] = {}
    for statement in statements:
        if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
            nodes[statement.name] = statement
        elif isinstance(statement, ast.Assign) and isinstance(statement.value, ast.Lambda):
            for target in statement.targets:
                if isinstance(target, ast.Name):
                    nodes[target.id] = statement.value
    return nodes


def _object_mutators(statements: list[ast.stmt]) -> frozenset[str]:
    """The method names of the module's classes that change the object they are called on."""
    methods: dict[str, list[ast.FunctionDef | ast.AsyncFunctionDef]] = {}
    for node in statements:
        if isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef):
                    methods.setdefault(item.name, []).append(item)
    return find_effects({}, methods, (), ()).methods


def _writes(
    function_nodes: dict[str, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda],
    state_names: frozenset[str],
    mutators: frozenset[str],
) -> dict[str, frozenset[str]]:
    """Return the state each function writes, itself or through module functions it calls."""
    direct: dict[str, set[str]] = {}
    calls: dict[str, set[str]] = {}
    for name, node in function_nodes.items():
        direct[name], calls[name] = _direct_writes(node, state_names, frozenset(function_nodes), mutators)
    is_changed = True
    while is_changed:
        is_changed = False
        for name, callees in calls.items():
            reached = set().union(*(direct[callee] for callee in callees)) - direct[name]
            if reached:
                direct[name] |= reached
                is_changed = True
    return {name: frozenset(names) for name, names in direct.items()}


def _direct_writes(
    node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda,
    state_names: frozenset[str],
    function_names: frozenset[str],
    mutators: frozenset[str],
) -> tuple[set[str], set[str]]:
    declared_global = {name for sub in ast.walk(node) if isinstance(sub, ast.Global) for name in sub.names}
    arguments = node.args
    local = {argument.arg for argument in [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]}
    local |= {argument.arg for argument in (arguments.vararg, arguments.kwarg) if argument}
    local |= {
        sub.id
        for sub in ast.walk(node)
        if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store) and sub.id not in declared_global
    }
    writes: set[str] = set()
    calls: set[str] = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store | ast.Del) and sub.id in declared_global:
            writes.add(sub.id)
        elif isinstance(sub, ast.Subscript | ast.Attribute) and isinstance(sub.ctx, ast.Store | ast.Del):
            writes.add(_root_name(sub))
        elif isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and sub.func.attr in mutators:
            writes.add(_root_name(sub.func.value))
        elif isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) and sub.func.id in function_names:
            calls.add(sub.func.id)
    return {name for name in writes if name in state_names and name not in local}, calls - local


def _root_name(node: ast.expr) -> str:
    while isinstance(node, ast.Subscript | ast.Attribute):
        node = node.value
    return node.id if isinstance(node, ast.Name) else ""


def _parameter_domains(
    target: Target, parameters: typing.Mapping[str, inspect.Parameter], notes: list[str]
) -> list[tuple[object, ...]]:
    """List each parameter's values; *args and **kwargs get tuples and dicts of their annotated type."""
    hints = typing.get_type_hints(target.definition, include_extras=True)
    domains: list[tuple[object, ...]] = []
    for name, parameter in parameters.items():
        has_default = parameter.default is not inspect.Parameter.empty
        if parameter.kind is inspect.Parameter.VAR_POSITIONAL:
            hint: object = tuple[hints[name], ...] if name in hints else None  # type: ignore[valid-type]
        elif parameter.kind is inspect.Parameter.VAR_KEYWORD:
            # A key that names another parameter would bind it twice, which no caller can do.
            named = {other.name for other in parameters.values() if other.kind is not inspect.Parameter.POSITIONAL_ONLY}
            free = tuple(key for key in KEYWORD_NAMES if key not in named)
            keys = typing.Literal[free] if free else typing.Never  # type: ignore[valid-type]
            hint = dict[keys, hints[name]] if name in hints else None  # type: ignore[valid-type]
        else:
            hint = hints.get(name)
        is_variadic = parameter.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
        try:
            if hint is None:
                raise UnlistableTypeError(f"its parameter {name} has no type hint, so tla-py can't list its values")
            values = list_values(hint, notes)
        except UnlistableTypeError as error:
            if not (has_default or is_variadic):
                raise
            empty: object = () if parameter.kind is inspect.Parameter.VAR_POSITIONAL else {}
            values = [parameter.default if has_default else empty]
            notes.append(f"{name} takes only {values[0]!r}: {error}")
        if has_default and not any(_same(value, parameter.default) for value in values):
            values = [*values, parameter.default]
        domains.append(tuple(values))
    count = math.prod(len(domain) for domain in domains)
    if count > MAX_VALUES:
        widest = max(range(len(domains)), key=lambda index: len(domains[index]))
        raise UnlistableTypeError(
            f"its parameters make {count:,} argument lists, over the {MAX_VALUES:,} limit; "
            f"its widest parameter is {list(parameters)[widest]} with {len(domains[widest]):,} values"
        )
    return domains


def _same(value: object, other: object) -> bool:
    return value is other or (type(value) is type(other) and value == other)

"""Read a Python file as a model: its state, its actions and its properties."""

import ast
import copy
import importlib.util
import inspect
import itertools
import math
import sys
import types
import typing
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from tla_py.domains import UnlistableTypeError, list_values
from tla_py.fingerprint import UnsupportedValueError, fingerprint
from tla_py.properties import DeclarationError, Declarations, read_declarations
from tla_py.realcode import environment_of

MAX_ARGUMENT_LISTS = 1_000_000
MUTATING_METHODS = frozenset(
    {
        "add", "append", "appendleft", "clear", "difference_update", "discard", "extend",
        "extendleft", "insert", "intersection_update", "pop", "popitem", "popleft", "remove",
        "reverse", "rotate", "setdefault", "sort", "symmetric_difference_update", "update",
    }
)  # fmt: skip

State = dict[str, object]


class ModelError(Exception):
    """The file can't be read as a model."""


@dataclass(frozen=True)
class Action:
    """A function that may change state, with every argument list to call it with."""

    name: str
    function: Callable[..., object]
    argument_lists: tuple[tuple[object, ...], ...]
    keyword_names: tuple[str, ...] = ()
    is_async: bool = False

    def call(self, arguments: tuple[object, ...]) -> object:
        """Call the function; the last len(keyword_names) arguments go by name."""
        split = len(arguments) - len(self.keyword_names)
        return self.function(*arguments[:split], **dict(zip(self.keyword_names, arguments[split:], strict=True)))

    def label(self, arguments: tuple[object, ...]) -> str:
        split = len(arguments) - len(self.keyword_names)
        shown = [repr(value) for value in arguments[:split]]
        shown += [f"{name}={value!r}" for name, value in zip(self.keyword_names, arguments[split:], strict=True)]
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

    function_nodes = _function_nodes(tree)
    unset_hints = _unset_hints(tree, module)
    declared = environment_of(module)
    data_names = [
        name
        for name in _assigned_names(tree)
        if name not in function_nodes
        and _is_data(getattr(module, name, None))
        and not (declared is not None and declared.owns(getattr(module, name)))
    ]
    untracked = {name: reason for name in data_names if (reason := _untrackable(getattr(module, name)))}
    state_names = tuple(name for name in data_names if name not in untracked) + tuple(unset_hints)
    writes = _writes(function_nodes, frozenset(state_names))
    written = frozenset(name for names in writes.values() for name in names)

    try:
        declarations = read_declarations(module, function_nodes, writes)
    except DeclarationError as error:
        raise ModelError(str(error)) from error
    exported = getattr(module, "__all__", None) or [name for name in function_nodes if not name.startswith("_")]
    actions: list[Action] = []
    properties: list[Property] = []
    skipped: list[tuple[str, str]] = []
    for name in exported:
        if name in declarations.names:
            continue
        function = getattr(module, name)
        if not inspect.isfunction(function):
            skipped.append((name, "it is not a plain function"))
            continue
        is_async = inspect.iscoroutinefunction(function)
        parameters = inspect.signature(function).parameters
        if not parameters and not writes.get(name) and not is_async:
            properties.append(Property(name, function))
            continue
        try:
            argument_lists = _argument_lists(function, parameters)
        except UnlistableTypeError as error:
            skipped.append((name, str(error)))
            continue
        keyword_names = tuple(
            parameter.name for parameter in parameters.values() if parameter.kind is inspect.Parameter.KEYWORD_ONLY
        )
        actions.append(Action(name, function, argument_lists, keyword_names, is_async))
    action_names = {action.name for action in actions}
    for name in declarations.fairness:
        if name not in action_names:
            raise ModelError(f"{name} is declared fair, but it is no action tla-py calls")

    base = {name: copy.deepcopy(getattr(module, name)) for name in state_names if name not in unset_hints}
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


def _assigned_names(tree: ast.Module) -> list[str]:
    names: list[str] = []
    for statement in tree.body:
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
    return not (
        callable(value)
        or isinstance(value, types.ModuleType)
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


def _unset_hints(tree: ast.Module, module: types.ModuleType) -> dict[str, object]:
    """Return the hints of top-level names declared with a type and no value."""
    names = [
        statement.target.id
        for statement in tree.body
        if isinstance(statement, ast.AnnAssign) and statement.value is None and isinstance(statement.target, ast.Name)
    ]
    if not names:
        return {}
    hints = typing.get_type_hints(module)
    return {name: hints[name] for name in names}


def _function_nodes(tree: ast.Module) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda]:
    nodes: dict[str, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda] = {}
    for statement in tree.body:
        if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
            nodes[statement.name] = statement
        elif isinstance(statement, ast.Assign) and isinstance(statement.value, ast.Lambda):
            for target in statement.targets:
                if isinstance(target, ast.Name):
                    nodes[target.id] = statement.value
    return nodes


def _writes(
    function_nodes: dict[str, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda], state_names: frozenset[str]
) -> dict[str, frozenset[str]]:
    """Return the state each function writes, itself or through module functions it calls."""
    direct: dict[str, set[str]] = {}
    calls: dict[str, set[str]] = {}
    for name, node in function_nodes.items():
        direct[name], calls[name] = _direct_writes(node, state_names, frozenset(function_nodes))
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
        elif isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and sub.func.attr in MUTATING_METHODS:
            writes.add(_root_name(sub.func.value))
        elif isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) and sub.func.id in function_names:
            calls.add(sub.func.id)
    return {name for name in writes if name in state_names and name not in local}, calls - local


def _root_name(node: ast.expr) -> str:
    while isinstance(node, ast.Subscript | ast.Attribute):
        node = node.value
    return node.id if isinstance(node, ast.Name) else ""


def _argument_lists(
    function: Callable[..., object], parameters: typing.Mapping[str, inspect.Parameter]
) -> tuple[tuple[object, ...], ...]:
    hints = typing.get_type_hints(function)
    domains = []
    for name, parameter in parameters.items():
        if parameter.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            continue
        if name not in hints:
            raise UnlistableTypeError(f"its parameter {name} has no type hint, so tla-py can't list its values")
        domains.append(list_values(hints[name]))
    count = math.prod(len(domain) for domain in domains)
    if count > MAX_ARGUMENT_LISTS:
        raise UnlistableTypeError(
            f"its parameters make {count:,} argument lists, over the {MAX_ARGUMENT_LISTS:,} limit"
        )
    return tuple(itertools.product(*domains))

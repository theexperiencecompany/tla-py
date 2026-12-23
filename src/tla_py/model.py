"""Read a Python file as a model: its state, its actions and its properties."""

import ast
import copy
import functools
import importlib.util
import inspect
import math
import re
import sys
import types
import typing
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from tla_py.callables import CallKind, NotAFunctionError, Target, resolve
from tla_py.domains import KEYWORD_NAMES, UnlistableTypeError, combined, list_values
from tla_py.effects import BUILTIN_MUTATORS, find_effects
from tla_py.evidence import OneOf, hints_with_evidence
from tla_py.fingerprint import UnsupportedValueError, fingerprint
from tla_py.hints import UnresolvedHint, type_hints
from tla_py.outside import Outside
from tla_py.properties import KIND_ATTRIBUTE, DeclarationError, Declarations, PropertyKind, read_declarations
from tla_py.realcode import EXPECTED_ATTRIBUTE, MAX_CALLS_ATTRIBUTE, METHOD_ATTRIBUTE, environment_of
from tla_py.toplevel import live_definitions
from tla_py.writes import state_writes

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

    @property
    def is_sampled(self) -> bool:
        """True when argument_lists holds only some of the combinations the domains make."""
        return len(self.argument_lists) < math.prod(len(domain) for domain in self.domains)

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
    # Functions with an invariant's signature that aren't checked as one, and why; nothing in the file marks them.
    unmarked_rules: tuple[tuple[str, str], ...] = ()
    # The class this model is one object of; empty for a file's functions.
    checked_class: str = ""
    # The project's values the search doesn't track, which a check must leave as they were, and its caches.
    untouched: Outside = field(default_factory=Outside)

    @property
    def is_async(self) -> bool:
        """True when some action starts an async call, so states hold tasks in flight."""
        return any(action.is_async for action in self.actions)

    def restore(self, state: State) -> None:
        """Bind the module's globals to a fresh copy of the state."""
        for clear in self.untouched.clear_caches:
            clear()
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
    # Copied before any value is listed: making a record runs its constructor, which may change this state.
    outside = Outside.of(module)
    # One deepcopy of all state keeps two names that hold one object holding one object.
    base = copy.deepcopy({name: getattr(module, name) for name in data_names if name not in untracked})
    unset_values = _unset_values(unset_hints, untracked)
    state_names = tuple(name for name in data_names if name not in untracked) + tuple(unset_values)
    mutators = BUILTIN_MUTATORS | _object_mutators(statements)
    writes = state_writes(function_nodes, frozenset(state_names), mutators)
    lost_writes = state_writes(function_nodes, frozenset(untracked), mutators)
    written = frozenset(name for names in writes.values() for name in names)

    try:
        declarations = read_declarations(module, function_nodes, writes)
    except DeclarationError as error:
        raise ModelError(str(error)) from error
    methods = {
        name: value
        for name in _assigned_names(statements)
        if isinstance(value := getattr(module, name, None), types.MethodType) or hasattr(value, METHOD_ATTRIBUTE)
    }
    for name, value in methods.items():
        declarations = _with_method_mark(declarations, name, value)
    exported = getattr(module, "__all__", None) or [
        name for name in (*function_nodes, *methods) if not name.startswith("_")
    ]
    actions: list[Action] = []
    properties: list[Property] = []
    skipped: list[tuple[str, str]] = []
    not_functions: list[tuple[str, str]] = []
    notes: dict[str, tuple[str, ...]] = {}
    targets: dict[str, Target] = {}
    unmarked_rules: list[tuple[str, str]] = []
    for name in exported:
        if name in declarations.names:
            continue
        try:
            if name in methods:
                target = _method_target(name, methods[name], module, (*state_names, *_declared_names(module)))
            else:
                target = resolve(name, getattr(module, name), module)
        except NotAFunctionError as error:
            # A method was exported to be called, so leaving it out is said aloud.
            (skipped if name in methods else not_functions).append((name, str(error)))
            continue
        if lost := sorted(lost_writes.get(name, ())):
            skipped.append((name, f"it writes {lost[0]}, which tla-py can't track as state: {untracked[lost[0]]}"))
            continue
        targets[name] = target
        parameters = inspect.signature(target.call).parameters
        is_rule = _is_rule(name, target, declarations, is_method=name in methods, writes=bool(writes.get(name)))
        if not is_rule and (reason := _why_not_a_rule(name, target, declarations, writes.get(name, frozenset()))):
            unmarked_rules.append((name, reason))
        if is_rule is None:
            continue
        if is_rule:
            properties.append(Property(name, target.call))
            if target.note:
                notes[name] = (target.note,)
            continue
        found: list[str] = [target.note] if target.note else []
        try:
            domains = parameter_domains(target.definition, parameters, found)
            argument_lists = arguments_of(domains, found)
        except UnlistableTypeError as error:
            skipped.append((name, str(error)))
            continue
        if found:
            notes[name] = tuple(found)
        kinds = tuple((parameter.name, parameter.kind) for parameter in parameters.values())
        actions.append(Action(name, target.call, argument_lists, kinds, target.is_async, tuple(domains)))
    action_names = {action.name for action in actions}
    for name in declarations.fairness:
        if name not in action_names:
            raise ModelError(f"{name} is declared fair, but it is no action tla-py calls")

    starts, is_every = combined(list(unset_values.values()))
    if not is_every:
        notes["starting states"] = (f"{len(starts)}, a sample of what {', '.join(unset_values)} may hold",)
    initial_states = tuple({**base, **dict(zip(unset_values, combination, strict=True))} for combination in starts)
    shown = tuple(name for name in state_names if name in written or name in unset_values) or state_names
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
        unmarked_rules=tuple(unmarked_rules),
        untouched=outside,
    )


def _why_not_a_rule(name: str, target: Target, declarations: Declarations, writes: frozenset[str]) -> str:
    """What keeps an unmarked function that takes nothing and returns bool from being an invariant, if anything does."""
    if name in declarations.actions or declarations.invariants or inspect.signature(target.call).parameters:
        return ""
    if not _returns_bool(target):
        return ""
    if target.is_async:
        return "is async"
    return f"writes {', '.join(sorted(writes))}" if writes else ""


def _returns_bool(target: Target) -> bool:
    return target.definition.__annotations__.get("return") in (bool, "bool")


def _is_rule(name: str, target: Target, declarations: Declarations, *, is_method: bool, writes: bool) -> bool | None:
    """True for an invariant or check, False for an action, None for a helper that is neither.

    @tla.invariant and @tla.action decide. A file that marks one of a kind leaves the unmarked functions of
    that shape alone; in a file that marks none, a function's shape decides.
    """
    if name in declarations.invariants or name in declarations.actions:
        return name in declarations.invariants
    has_rule_shape = not inspect.signature(target.call).parameters and not writes and not target.is_async
    if is_method:
        has_rule_shape = has_rule_shape and _returns_bool(target)
    marked = declarations.invariants if has_rule_shape else declarations.actions
    return None if marked else has_rule_shape


def _with_method_mark(declarations: Declarations, name: str, value: object) -> Declarations:
    """The declarations with an exported method's own @tla.invariant or @tla.action."""
    method = getattr(value, METHOD_ATTRIBUTE, value)
    kind = getattr(method, KIND_ATTRIBUTE, None)
    if kind is PropertyKind.ACTION:
        return replace(declarations, actions=declarations.actions | {name})
    if kind is not PropertyKind.INVARIANT:
        return declarations
    if inspect.signature(method).parameters or inspect.iscoroutinefunction(inspect.unwrap(method.__func__)):
        raise ModelError(f"{name} is declared invariant; it can't take parameters or be async")
    return replace(declarations, invariants=declarations.invariants | {name})


def _declared_names(module: types.ModuleType) -> tuple[str, ...]:
    """The names bound to objects tla.state(...) or tla.environment(...) declares: restored in place, not copied."""
    declared = environment_of(module)
    return () if declared is None else tuple(name for name, value in vars(module).items() if declared.owns(value))


def _method_target(name: str, value: object, module: types.ModuleType, state_names: tuple[str, ...]) -> Target:
    """A method of an object the module holds, exported by name: buy = service.buy.

    Every state holds its own copy of the object, so the call looks the method up on the one bound now.
    """
    method = getattr(value, METHOD_ATTRIBUTE, value)
    owner = next((held for held in state_names if getattr(module, held) is method.__self__), None)
    if owner is None:
        raise NotAFunctionError(
            f"{name} is a method of an object no variable of the module holds, so tla-py can't track what it "
            "changes; bind the object to a name first"
        )

    @functools.wraps(method)
    def call(*arguments: object, **keywords: object) -> object:
        return getattr(getattr(module, owner), method.__name__)(*arguments, **keywords)

    call.__signature__ = inspect.signature(method)  # type: ignore[attr-defined]
    for attribute in (MAX_CALLS_ATTRIBUTE, EXPECTED_ATTRIBUTE):
        if hasattr(value, attribute):
            setattr(call, attribute, getattr(value, attribute))
    # Unwrapped: under a plain wrapper the method may still be async def.
    return Target(call, inspect.unwrap(method.__func__), "", runs_definition_only=False, kind=CallKind.METHOD)


def _import(path: Path) -> types.ModuleType:
    package_root = _package_root(path)
    if package_root != path.parent:
        # Inside a package: import it by its dotted name so relative imports resolve.
        if str(package_root) not in sys.path:
            sys.path.insert(0, str(package_root))
        dotted = ".".join(path.relative_to(package_root).with_suffix("").parts)
        return importlib.import_module(dotted)
    # As python model.py does: the files next to the model can be imported.
    if str(path.parent) not in sys.path:
        sys.path.insert(0, str(path.parent))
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
    hints = type_hints(module)
    return {name: hints[name] for name in names}


def _unset_values(hints: dict[str, object], untracked: dict[str, str]) -> dict[str, list[object]]:
    """The values each unset name starts from; one whose type has no list of values stays unset, and untracked."""
    values: dict[str, list[object]] = {}
    for name, hint in hints.items():
        try:
            values[name] = list_values(hint)
        except UnlistableTypeError as error:
            untracked[name] = f"it has no value, and its type is {error}"
    return values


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


def parameter_domains(
    definition: object, parameters: typing.Mapping[str, inspect.Parameter], notes: list[str]
) -> list[tuple[object, ...]]:
    """List each parameter's values; *args and **kwargs get tuples and dicts of their annotated type."""
    hints = hints_with_evidence(definition) if isinstance(definition, types.FunctionType) else type_hints(definition)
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
                raise UnlistableTypeError(f"its parameter {name} has no type hint, and nothing else says what it takes")
            if isinstance(hint, UnresolvedHint):
                raise UnlistableTypeError(f"its parameter {name} is a {hint}, which the running module doesn't define")
            values = list_values(hint, notes)
            if isinstance(hint, OneOf):
                notes.append(f"{name} takes {hint!r}, going by {hint.source}")
        except UnlistableTypeError as error:
            if not (has_default or is_variadic):
                raise
            empty: object = () if parameter.kind is inspect.Parameter.VAR_POSITIONAL else {}
            values = [parameter.default if has_default else empty]
            notes.append(f"{name} takes only {values[0]!r}: {error}")
        if has_default and not any(_same(value, parameter.default) for value in values):
            values = [*values, parameter.default]
        domains.append(tuple(values))
    return domains


def arguments_of(domains: list[tuple[object, ...]], notes: list[str]) -> tuple[tuple[object, ...], ...]:
    """Every argument list the domains make, or a sample when there are too many to try."""
    lists, is_every = combined(domains)
    if not is_every:
        count = math.prod(len(domain) for domain in domains)
        notes.append(f"with {len(lists):,} of the {count:,} argument lists its parameters make, a sample")
    return tuple(lists)


def _same(value: object, other: object) -> bool:
    return value is other or (type(value) is type(other) and value == other)

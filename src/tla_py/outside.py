"""State the model's own project keeps outside the model file, found by running the model and then tracked.

A model often drives code in other files: counter.increment() changes a global of counter.py, and
app.cart.add() an object app.py made. Left out of the state, those changes would leak from one path of the
search into the next and a rule about them would never be checked. track() runs the model briefly, sees what
changes in the project's modules, and declares it the way tla.state(...) does. Libraries are left alone.
"""

import ast
import builtins
import contextlib
import copy
import dataclasses
import functools
import importlib.util
import sys
import sysconfig
import types
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from itertools import accumulate
from pathlib import Path

from tla_py.fingerprint import fingerprint_each, is_instance, top_level_key
from tla_py.realcode import ENVIRONMENT_ATTRIBUTE, Environment, environment_of
from tla_py.snapshot import Snapshot

PACKAGE = Path(__file__).resolve().parent
LIBRARY_ROOTS = tuple(Path(sysconfig.get_path(kind)).resolve() for kind in ("stdlib", "platstdlib"))
LIBRARY_FOLDERS = frozenset({"site-packages", "dist-packages"})


class UntrackedStateError(BaseException):
    """State outside the model changed during a check, and the search did not know to restore it."""


@dataclass(frozen=True)
class Binding:
    """One name of a project module; as a stand-in it only shows its value, since TrackedState holds them all."""

    name: str
    module: types.ModuleType
    attribute: str
    original: object

    @property
    def value(self) -> object:
        return getattr(self.module, self.attribute, _UNBOUND)

    def capture(self) -> None:
        return None

    def restore(self) -> None:
        return None

    def key(self) -> object:
        return ()

    def show(self) -> object:
        return copy.deepcopy(self.value)

    def deadlines(self) -> Iterable[float]:
        return ()

    def key_object(self, value: object) -> object | None:
        return ("stand-in", self.name) if self.owns(value) else None

    def owns(self, value: object) -> bool:
        return value is self.original and _is_changeable(value)


@dataclass
class TrackedState:
    """Several bindings as one piece of state: two that share an object must still share it in every state."""

    bindings: list[Binding]
    snapshot: Snapshot = field(init=False)
    # Shown binding by binding, never as one value.
    name: str = ""

    def __post_init__(self) -> None:
        self.capture()

    def capture(self) -> None:
        self.snapshot = Snapshot(binding.original for binding in self.bindings)

    def is_unchanged(self) -> bool:
        return all(binding.value is binding.original for binding in self.bindings) and self.snapshot.is_unchanged()

    def restore(self) -> None:
        self.snapshot.restore()
        for binding in self.bindings:
            setattr(binding.module, binding.attribute, binding.original)

    def _contents(self) -> list[object]:
        return [binding.value for binding in self.bindings]

    def key(self) -> object:
        return fingerprint_each(self._contents())

    def show(self) -> object:
        return None

    def deadlines(self) -> Iterable[float]:
        return ()

    def key_object(self, value: object) -> object | None:
        return None

    def owns(self, value: object) -> bool:
        return False


class _Unbound:
    """A name the code deleted."""

    def __repr__(self) -> str:
        return "<deleted>"


_UNBOUND = _Unbound()


@dataclass
class Outside:
    """Every value of the project's other modules that a model could change, as it was before the model ran."""

    bindings: list[Binding] = field(default_factory=list)
    keys: list[object] = field(default_factory=list)
    states: list[TrackedState] = field(default_factory=list)
    # Empties the functools caches the code under check fills: a cached value must not outlive the path that made it.
    clear_caches: list[Callable[[], None]] = field(default_factory=list)
    # False for a model that declares its own outside state: then only the caches are this object's business.
    has_values: bool = True
    # The functions a probe called without any of these values changing.
    harmless: set[str] = field(default_factory=set)

    @classmethod
    def of(cls, module: types.ModuleType) -> "Outside":
        found = cls(has_values=environment_of(module) is None)
        found.clear_caches += caches_of([module])
        found.add(project_modules(module))
        return found

    def add(self, modules: Iterable[types.ModuleType]) -> None:
        """Record what these modules hold now."""
        added = [held for other in modules for held in _bindings(other)] if self.has_values else []
        self.bindings += [binding for binding, _ in added]
        self.keys += [key for _, key in added]
        if added:
            self.states.append(TrackedState([binding for binding, _ in added]))
        self.clear_caches += caches_of(modules)

    def add_constants(self, module: types.ModuleType, written: Iterable[str]) -> set[str]:
        """Record the file's own names that no function writes, and return them: copying each for every call is slow.

        A name that shares an object with one that is written changes with it, so it stays state.
        """
        shared = Snapshot([vars(module).get(name) for name in written]).nodes
        added = [
            (binding, key)
            for binding, key in _bindings(module)
            if binding.attribute not in written and shared.keys().isdisjoint(Snapshot([binding.original]).nodes)
        ]
        self.bindings += [binding for binding, _ in added]
        self.keys += [key for _, key in added]
        if added:
            self.states.append(TrackedState([binding for binding, _ in added]))
        return {binding.attribute for binding, _ in added}

    @contextlib.contextmanager
    def watching(self) -> Iterator[None]:
        """Also record a project module that code imports while the block runs, before that code can use it."""
        known = set(sys.modules)
        original, depth = builtins.__import__, 0

        def import_and_record(*arguments: object, **keywords: object) -> object:
            nonlocal depth
            depth += 1
            try:
                return original(*arguments, **keywords)  # type: ignore[arg-type]
            finally:
                depth -= 1
                if depth == 0 and len(sys.modules) != len(known):
                    fresh = [sys.modules[name] for name in list(sys.modules) if name not in known]
                    known.update(sys.modules)
                    self.add([item for item in fresh if is_project_module(item)])

        builtins.__import__ = import_and_record  # type: ignore[assignment]
        try:
            yield
        finally:
            builtins.__import__ = original

    def changed(self) -> list[Binding]:
        """The bindings that hold something else now; one object under several names is given once."""
        if all(state.is_unchanged() for state in self.states):
            return []
        found: list[Binding] = []
        for binding, key in zip(self.bindings, self.keys, strict=True):
            if _key(binding.value) != key and not any(
                binding.value is other.value and binding.owns(other.original) for other in found
            ):
                found.append(binding)
        return found

    def restore(self) -> None:
        for state in self.states:
            state.restore()

    def split(self, names: set[str]) -> tuple[list[Binding], "Outside"]:
        """The bindings with these names and every other name for the same objects; and the rest, unchanged so far."""
        chosen = [binding for binding in self.bindings if binding.name in names]
        reached = Snapshot(binding.original for binding in chosen).nodes
        tracked, rest = [], Outside(clear_caches=self.clear_caches)
        for binding, key in zip(self.bindings, self.keys, strict=True):
            if binding.name in names or not reached.keys().isdisjoint(Snapshot([binding.original]).nodes):
                tracked.append(binding)
            else:
                rest.bindings.append(binding)
                rest.keys.append(key)
        rest.states = [TrackedState(rest.bindings[:])] if rest.bindings else []
        return tracked, rest

    def verify(self) -> None:
        """Fail when a value the search didn't track changed: states past that point may be wrong."""
        late = self.changed()
        if late:
            names = ", ".join(binding.name for binding in late)
            raise UntrackedStateError(
                f"the check changed {names}, which tla-py didn't track; declare it with tla_py.state(...)"
            )


def declare(module: types.ModuleType, bindings: list[Binding], shown: set[str]) -> None:
    """Track these bindings as the model's state, as tla.state(...) would, and show the named ones."""
    environment = environment_of(module) or Environment()
    environment.stand_ins += [TrackedState(bindings), *(binding for binding in bindings if binding.name in shown)]
    setattr(module, ENVIRONMENT_ATTRIBUTE, environment)


@contextlib.contextmanager
def forgetting_imports() -> Iterator[None]:
    """Forget the project modules the block imports: the next file may import another module by the same name."""
    before, path = set(sys.modules), list(sys.path)
    try:
        yield
    finally:
        for name in set(sys.modules) - before:
            if is_project_module(sys.modules[name]):
                del sys.modules[name]
        sys.path[:] = path


@contextlib.contextmanager
def tracking_only_here(module: types.ModuleType, outside: Outside) -> Iterator[None]:
    """Undo what track() declared and what a stopped check left behind: the file's next model starts afresh."""
    declared = environment_of(module)
    try:
        yield
    finally:
        outside.restore()
        if declared is None and environment_of(module) is not None:
            delattr(module, ENVIRONMENT_ATTRIBUTE)


def project_modules(module: types.ModuleType) -> list[types.ModuleType]:
    """The modules the model imports, directly or through one another, that are the project's own files."""
    found: dict[str, types.ModuleType] = {}
    pending = [module]
    while pending:
        for name in _imported_names(pending.pop()):
            other = sys.modules.get(name)
            if other is not None and other is not module and name not in found and is_project_module(other):
                found[name] = other
                pending.append(other)
    return list(found.values())


def imported_by_calls(modules: Iterable[types.ModuleType]) -> str:
    """The name of a module of the project's own that isn't loaded yet, and that a function imports; empty if none."""
    for module in modules:
        for name in _imported_names(module, by_calls=True):
            parents = name.split(".")
            # The first of them that isn't loaded, as to look for one further in would load it.
            missing = next((part for part in accumulate(parents, "{}.{}".format) if part not in sys.modules), None)
            if missing is not None and _is_project_name(missing):
                return missing
    return ""


def _is_project_name(name: str) -> bool:
    try:
        spec = importlib.util.find_spec(name)
    except (ImportError, ValueError):
        return False
    return spec is not None and str(spec.origin).endswith(".py") and is_project_file(str(spec.origin))


def is_project_module(module: types.ModuleType) -> bool:
    """True for a module whose source is neither the standard library's, an installed package's nor tla-py's."""
    source = getattr(module, "__file__", None)
    return bool(source) and str(source).endswith(".py") and is_project_file(str(source))


@functools.lru_cache(maxsize=10_000)
def is_project_file(source: str) -> bool:
    path = Path(source).resolve()
    return not (
        LIBRARY_FOLDERS & set(path.parts) or any(path.is_relative_to(root) for root in (*LIBRARY_ROOTS, PACKAGE))
    )


def caches_of(modules: Iterable[types.ModuleType]) -> list[Callable[[], None]]:
    """How to empty each functools cache of these modules' functions and methods."""
    found: list[Callable[[], None]] = []
    for owner in modules:
        for value in list(vars(owner).values()):
            inner = vars(value).values() if isinstance(value, type) and value.__module__ == owner.__name__ else ()
            for item in (value, *inner):
                function = item.__func__ if isinstance(item, staticmethod | classmethod) else item
                if isinstance(function, functools._lru_cache_wrapper):
                    found.append(function.cache_clear)
    return found


def _bindings(module: types.ModuleType) -> Iterator[tuple[Binding, object]]:
    """The module's names whose values may change and that tla-py can copy and compare, each with its key."""
    for attribute, value in list(vars(module).items()):
        if attribute.startswith("__") or not _may_change(value):
            continue
        key = _key(value) if _can_be_copied(value) else None
        if key is not None:
            yield Binding(f"{module.__name__.rpartition('.')[2]}.{attribute}", module, attribute, value), key


def _key(value: object) -> object | None:
    """The value's key; None for one tla-py can't compare."""
    if value is _UNBOUND:
        return ("unbound",)
    try:
        return top_level_key(value)
    except Exception:  # noqa: BLE001 - reading it runs the value's own code
        return None


def _can_be_copied(value: object) -> bool:
    try:
        copy.deepcopy(value)
    except Exception:  # noqa: BLE001 - as above
        return False
    return True


def _is_changeable(value: object) -> bool:
    return bool(Snapshot([value]).nodes)


def _imported_names(module: types.ModuleType, *, by_calls: bool = False) -> Iterator[str]:
    """The absolute name of every module an import statement in the module's source, or in its functions, may bind."""
    try:
        tree = ast.parse(Path(str(module.__file__)).read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return
    functions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)]
    for node in (node for part in (functions if by_calls else [tree]) for node in ast.walk(part)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            name = "." * node.level + (node.module or "")
            try:
                base = importlib.util.resolve_name(name, module.__package__) if node.level else name
            except ImportError:
                continue
            yield base
            for alias in node.names:
                yield f"{base}.{alias.name}"


def _may_change(value: object) -> bool:
    """True for data and for objects of the project's own classes: a library's object is that library's business."""
    if value is None or isinstance(value, bool | int | float | str | bytes | tuple | list | dict | set | frozenset):
        return True
    owner = sys.modules.get(type(value).__module__)
    is_own_class = owner is not None and is_project_module(owner)
    return is_own_class and (is_instance(value) or dataclasses.is_dataclass(value))

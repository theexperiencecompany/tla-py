"""State the model's own project keeps outside the model file, found by running the model and then tracked.

A model often drives code in other files: counter.increment() changes a global of counter.py, and
app.cart.add() an object app.py made. Left out of the state, those changes would leak from one path of the
search into the next and a rule about them would never be checked. track() runs the model briefly, sees what
changes in the project's modules, and declares it the way tla.state(...) does. Libraries are left alone.
"""

import ast
import copy
import dataclasses
import functools
import importlib.util
import sys
import sysconfig
import types
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from tla_py.fingerprint import fingerprint, is_instance
from tla_py.realcode import (
    ENVIRONMENT_ATTRIBUTE,
    Environment,
    EnvironmentDeclarationError,
    ObjectState,
    environment_of,
)

PACKAGE = Path(__file__).resolve().parent
LIBRARY_ROOTS = tuple(Path(sysconfig.get_path(kind)).resolve() for kind in ("stdlib", "platstdlib"))
LIBRARY_FOLDERS = frozenset({"site-packages", "dist-packages"})


class UntrackedStateError(BaseException):
    """State outside the model changed during a check, and the search did not know to restore it."""


@dataclass
class ModuleValue:
    """One name of a project module: what it is bound to, and the contents of that object."""

    name: str
    module: types.ModuleType
    attribute: str
    original: object = None
    contents: ObjectState | None = None

    def __post_init__(self) -> None:
        self.original = getattr(self.module, self.attribute)
        if isinstance(self.original, dict | list | set) or hasattr(self.original, "__dict__"):
            # Restored in place: a module that imported the object by name holds the same one.
            self.contents = ObjectState(self.name, self.original)
        self.capture()
        self.key()

    def capture(self) -> None:
        if self.contents is not None:
            self.contents.capture()

    def restore(self) -> None:
        if self.contents is not None:
            self.contents.restore()
        setattr(self.module, self.attribute, self.original)

    def key(self) -> object:
        return fingerprint(getattr(self.module, self.attribute))

    def show(self) -> object:
        return copy.deepcopy(getattr(self.module, self.attribute))

    def deadlines(self) -> Iterable[float]:
        return ()

    def key_object(self, value: object) -> object | None:
        return ("stand-in", self.name) if self.contents is not None and value is self.original else None

    def owns(self, value: object) -> bool:
        return self.contents is not None and value is self.original


@dataclass
class Outside:
    """Every value of the project's other modules that a model could change."""

    values: list[ModuleValue] = field(default_factory=list)
    keys: list[object] = field(default_factory=list)

    @classmethod
    def of(cls, module: types.ModuleType) -> "Outside":
        found = cls()
        seen: set[int] = set()
        for other in project_modules(module):
            for attribute, value in list(vars(other).items()):
                if attribute.startswith("__") or id(value) in seen or not _may_change(value):
                    continue
                held = _held(other, attribute)
                if held is None:
                    continue
                if held.contents is not None:
                    seen.add(id(value))
                found.values.append(held)
                found.keys.append(held.key())
        return found

    def changed(self) -> list[ModuleValue]:
        return [value for value, key in zip(self.values, self.keys, strict=True) if value.key() != key]

    def restore(self) -> None:
        for value in self.values:
            value.restore()

    def split(self, names: set[str]) -> tuple[list[ModuleValue], "Outside"]:
        """The values with these names, and the rest, which a check must not change."""
        rest = Outside()
        for value, key in zip(self.values, self.keys, strict=True):
            if value.name not in names:
                rest.values.append(value)
                rest.keys.append(key)
        return [value for value in self.values if value.name in names], rest

    def verify(self) -> None:
        """Fail when a value the search didn't track changed: states past that point may be wrong."""
        late = self.changed()
        if late:
            self.restore()
            names = ", ".join(value.name for value in late)
            raise UntrackedStateError(
                f"the check changed {names}, which tla-py didn't track; declare it with tla_py.state(...)"
            )


def declare(module: types.ModuleType, values: list[ModuleValue]) -> None:
    """Track these values as the model's state, as tla.state(...) would."""
    environment = environment_of(module) or Environment()
    environment.stand_ins.extend(values)
    setattr(module, ENVIRONMENT_ATTRIBUTE, environment)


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


def is_project_module(module: types.ModuleType) -> bool:
    """True for a module whose source is neither the standard library's, an installed package's nor tla-py's."""
    source = getattr(module, "__file__", None)
    if not source or not str(source).endswith(".py"):
        return False
    path = Path(source).resolve()
    return not (
        LIBRARY_FOLDERS & set(path.parts) or any(path.is_relative_to(root) for root in (*LIBRARY_ROOTS, PACKAGE))
    )


def caches_of(module: types.ModuleType) -> list[Callable[[], None]]:
    """How to empty each functools cache of the model's and the project's functions and methods."""
    found: list[Callable[[], None]] = []
    for owner in (module, *project_modules(module)):
        for value in list(vars(owner).values()):
            inner = vars(value).values() if isinstance(value, type) and value.__module__ == owner.__name__ else ()
            for item in (value, *inner):
                function = item.__func__ if isinstance(item, staticmethod | classmethod) else item
                if isinstance(function, functools._lru_cache_wrapper):
                    found.append(function.cache_clear)
    return found


def _held(module: types.ModuleType, attribute: str) -> ModuleValue | None:
    """The value a module's name is bound to, or None when tla-py can't copy and compare it."""
    try:
        return ModuleValue(f"{module.__name__.rpartition('.')[2]}.{attribute}", module, attribute)
    except (Exception, EnvironmentDeclarationError):  # noqa: BLE001 - copying runs the value's own code
        return None


def _imported_names(module: types.ModuleType) -> Iterator[str]:
    """The absolute name of every module an import statement in the module's source may bind."""
    try:
        tree = ast.parse(Path(str(module.__file__)).read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return
    for node in ast.walk(tree):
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

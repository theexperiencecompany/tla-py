"""Read type hints one by one, so a hint only a type checker can resolve costs that hint and nothing else."""

import ast
import contextlib
import functools
import importlib.util
import sys
import types
import typing
from pathlib import Path


class UnresolvedHint:
    """A hint that names something the running module doesn't have, such as an import under TYPE_CHECKING."""

    def __init__(self, text: str) -> None:
        self.text = text

    def __repr__(self) -> str:
        return self.text


def type_hints(owner: object) -> dict[str, object]:
    """typing.get_type_hints(owner), with an UnresolvedHint for each hint it can't evaluate."""
    try:
        return typing.get_type_hints(owner, include_extras=True)
    except Exception:  # noqa: BLE001 - evaluating a hint runs the module's own expression
        # A class's hints include the ones it inherits, each evaluated where its own class was written.
        written = reversed(owner.__mro__) if isinstance(owner, type) else (owner,)
        return {
            name: _resolve(place, name, hint)
            for place in written
            for name, hint in getattr(place, "__annotations__", {}).items()
        }


@functools.lru_cache(maxsize=1_000)
def _only_for_checkers(path: str, package: str | None) -> dict[str, object]:
    """What a file imports under if TYPE_CHECKING, imported now; what isn't there to import is left out."""
    try:
        tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return {}
    blocks = [node for node in ast.walk(tree) if isinstance(node, ast.If)]
    imports = [node for block in blocks if ast.unparse(block.test).endswith("TYPE_CHECKING") for node in block.body]
    found: dict[str, object] = {}
    for node in imports:
        for alias in node.names if isinstance(node, ast.Import | ast.ImportFrom) else []:
            with contextlib.suppress(Exception):
                found[alias.asname or alias.name] = _imported(node, alias.name, package)
    return found


def _imported(node: ast.Import | ast.ImportFrom, name: str, package: str | None) -> object:
    if isinstance(node, ast.Import):
        # import a.b binds a, and a hint then says a.b.C.
        return importlib.import_module(name)
    source = importlib.util.resolve_name("." * node.level + (node.module or ""), package)
    module = importlib.import_module(source)
    return getattr(module, name) if hasattr(module, name) else importlib.import_module(f"{source}.{name}")


def _resolve(owner: object, name: str, hint: object) -> object:
    """One hint, evaluated where its owner was written."""
    if isinstance(owner, types.ModuleType):
        namespace = vars(owner)
    else:
        module = getattr(owner, "__globals__", None) or vars(sys.modules[owner.__module__])
        parameters = {parameter.__name__: parameter for parameter in getattr(owner, "__type_params__", ())}
        # As typing.get_type_hints looks names up: the module's first, then the class's own.
        namespace = {**(vars(owner) if isinstance(owner, type) else {}), **parameters, **module}
    namespace = {**_only_for_checkers(str(namespace.get("__file__", "")), namespace.get("__package__")), **namespace}

    def holder() -> None: ...

    holder.__annotations__ = {name: hint}
    try:
        return typing.get_type_hints(holder, globalns=namespace, include_extras=True)[name]
    except Exception:  # noqa: BLE001 - as above
        return UnresolvedHint(hint if isinstance(hint, str) else repr(hint))

"""Read type hints one by one, so a hint only a type checker can resolve costs that hint and nothing else."""

import sys
import types
import typing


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


def _resolve(owner: object, name: str, hint: object) -> object:
    """One hint, evaluated where its owner was written."""
    if isinstance(owner, types.ModuleType):
        namespace = vars(owner)
    else:
        namespace = getattr(owner, "__globals__", None) or vars(sys.modules[owner.__module__])

    def holder() -> None: ...

    holder.__annotations__ = {name: hint}
    try:
        return typing.get_type_hints(holder, globalns=namespace, include_extras=True)[name]
    except Exception:  # noqa: BLE001 - as above
        return UnresolvedHint(hint if isinstance(hint, str) else repr(hint))

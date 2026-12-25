"""Print a state's values so a person can read them: an object without a __repr__ by what it holds."""

from tla_py.fingerprint import instance_fields, is_instance
from tla_py.guard import CALL_ERRORS, RefusedCallError, guarded, time_limit

_CONTAINERS = (list, tuple, set, frozenset, dict)


# A call with a whole document in it would fill the screen; the replay command names the call exactly.
SHOWN = 300
SHOW_SECONDS = 0.05


def shortened(text: str) -> str:
    """The text on one line, its middle left out when it is long."""
    text = " ".join(text.split())
    return text if len(text) <= SHOWN else f"{text[: SHOWN * 2 // 3]} ... {text[-SHOWN // 3 :]}"


def show_soon(value: object) -> str:
    """show(value), or only its class when its own __repr__ takes long or fails."""
    try:
        with guarded({}) as guard, time_limit(seconds=SHOW_SECONDS):
            shown = show(value)
    except (*CALL_ERRORS, RefusedCallError):
        return f"<{type(value).__qualname__}>"
    return f"<{type(value).__qualname__}>" if guard.reason else shown


def show(value: object) -> str:
    """repr(value), with each object whose class defines no __repr__ as Class(name=value, ...).

    An object is written out where it first appears and as Class(...) after that: two names often hold one object.
    """
    return _show(value, set())


def _show(value: object, shown: set[int]) -> str:
    if type(value) in _CONTAINERS and value and _holds_plain_object(value, set()):
        opening, closing = {list: "[]", tuple: "()", set: "{}", dict: "{}", frozenset: ("frozenset({", "})")}[
            type(value)
        ]
        if id(value) in shown:
            return f"{opening}...{closing}"
        shown.add(id(value))
        if isinstance(value, dict):
            items = [f"{_show(key, shown)}: {_show(item, shown)}" for key, item in value.items()]
        else:
            items = [_show(item, shown) for item in value]  # type: ignore[attr-defined]
        return opening + ", ".join(items) + ("," if type(value) is tuple and len(items) == 1 else "") + closing
    if not _is_plain_object(value):
        return repr(value)
    name = type(value).__qualname__
    if id(value) in shown:
        return f"{name}(...)"
    shown.add(id(value))
    return f"{name}({', '.join(f'{field}={_show(item, shown)}' for field, item in instance_fields(value).items())})"


def _is_plain_object(value: object) -> bool:
    return is_instance(value) and type(value).__repr__ is object.__repr__


def _holds_plain_object(value: object, seen: set[int]) -> bool:
    if id(value) in seen:
        return False
    seen.add(id(value))
    if isinstance(value, dict):
        return any(_holds_plain_object(item, seen) for pair in value.items() for item in pair)
    if isinstance(value, list | tuple | set | frozenset):
        return any(_holds_plain_object(item, seen) for item in value)
    return _is_plain_object(value)

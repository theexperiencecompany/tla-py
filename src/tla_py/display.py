"""Print a state's values so a person can read them: an object without a __repr__ by what it holds."""

from tla_py.fingerprint import instance_fields, is_instance


def show(value: object) -> str:
    """repr(value), with each object whose class defines no __repr__ as Class(name=value, ...)."""
    return _show(value, ())


def _show(value: object, inside: tuple[int, ...]) -> str:
    if id(value) in inside:
        return "..."
    within = (*inside, id(value))
    if type(value) in (list, tuple, set, frozenset, dict) and value and _holds_plain_object(value, ()):
        if isinstance(value, dict):
            return "{" + ", ".join(f"{_show(key, within)}: {_show(item, within)}" for key, item in value.items()) + "}"
        items = [_show(item, within) for item in value]  # type: ignore[attr-defined]
        opening, closing = {list: "[]", tuple: "()", set: "{}", frozenset: ("frozenset({", "})")}[type(value)]
        return opening + ", ".join(items) + ("," if type(value) is tuple and len(items) == 1 else "") + closing
    if not _is_plain_object(value):
        return repr(value)
    fields = ", ".join(f"{name}={_show(item, within)}" for name, item in instance_fields(value).items())
    return f"{type(value).__qualname__}({fields})"


def _is_plain_object(value: object) -> bool:
    return is_instance(value) and type(value).__repr__ is object.__repr__


def _holds_plain_object(value: object, inside: tuple[int, ...]) -> bool:
    if id(value) in inside:
        return False
    if isinstance(value, dict):
        return any(_holds_plain_object(item, (*inside, id(value))) for pair in value.items() for item in pair)
    if isinstance(value, list | tuple | set | frozenset):
        return any(_holds_plain_object(item, (*inside, id(value))) for item in value)
    return _is_plain_object(value)

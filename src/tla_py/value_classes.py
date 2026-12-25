"""Namedtuples and dict subclasses: values of a builtin type that also carry their class.

A namedtuple is a tuple that knows its class and field names, [t |-> "tuple", v, n, cls, f]:
indexing, unpacking, len and == read v as for any tuple, x.field and _replace read f. A dict
subclass is a dict that knows its class, [t |-> "dict", k, v, n, cls], so d[k] can run its
__missing__. n is the class's __name__ (what type() and error messages print); cls names the
class by module and qualified name, so a trace TLC prints decodes back to an instance of it.
Operations that make a new tuple or dict (slicing, +, *, copy(), dict(d)) give a plain one, as
Python's do.
"""

import importlib
import sys

# What every class body holds, and what collections.namedtuple adds to the class it makes.
CLASS_BODY = frozenset(
    {
        "__doc__",
        "__module__",
        "__qualname__",
        "__dict__",
        "__weakref__",
        "__annotations__",
        "__orig_bases__",
        "__firstlineno__",
        "__static_attributes__",
        "__parameters__",
        "__slotnames__",
        # Python 3.14's, for annotations worked out when they are asked for.
        "__annotate_func__",
        "__annotations_cache__",
        "__classdictcell__",
    }
)
NAMEDTUPLE_MADE = frozenset(
    {
        "__slots__",
        "__match_args__",
        "__getnewargs__",
        "__new__",
        "__repr__",
        "_make",
        "_replace",
        "_asdict",
        "__replace__",
    }
    | {"_fields", "_field_defaults"}
)
DICT_HOOK = "__missing__"


def is_named_tuple(cls: type) -> bool:
    return issubclass(cls, tuple) and isinstance(getattr(cls, "_fields", None), tuple)


def is_dict_subclass(cls: type) -> bool:
    return issubclass(cls, dict) and cls is not dict


def is_value_class(cls: object) -> bool:
    return isinstance(cls, type) and (is_named_tuple(cls) or is_dict_subclass(cls))


def class_key(cls: type) -> str:
    return f"{cls.__module__}:{cls.__qualname__}"


def load_class(key: str) -> type:
    """The class a value's cls names: a module tla-py loaded, or one it imports."""
    module_name, qualname = key.split(":", 1)
    owner: object = sys.modules.get(module_name) or importlib.import_module(module_name)
    for part in qualname.split("."):
        owner = getattr(owner, part)
    return owner  # type: ignore[return-value]


def refusal(cls: type) -> str | None:
    """Why tla-py can't translate values of this class; None when it can."""
    made = NAMEDTUPLE_MADE | set(getattr(cls, "_fields", ())) if is_named_tuple(cls) else frozenset({DICT_HOOK})
    for base in cls.__mro__:
        if base in (tuple, dict, object) or base.__module__ == "typing":
            continue
        own = set(vars(base)) - CLASS_BODY - made
        if own:
            listed = ", ".join(sorted(own))
            return f"{cls.__qualname__} defines {listed}, which tla-py doesn't translate on a {_kind(cls)}"
    return None


def missing_method(cls: type) -> object | None:
    """The __missing__ a dict subclass defines, or None."""
    return next((vars(base)[DICT_HOOK] for base in cls.__mro__ if DICT_HOOK in vars(base)), None)


def _kind(cls: type) -> str:
    return "namedtuple" if is_named_tuple(cls) else "dict subclass"

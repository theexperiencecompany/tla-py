"""The type a docstring gives a parameter, in the Sphinx, Google and NumPy styles."""

import builtins
import collections.abc
import functools
import inspect
import re
import types
import typing

_SPHINX_TYPE = r"^\s*:type\s+\*{{0,2}}{name}\s*:\s*(?P<type>.+)$"
_SPHINX_PARAM = r"^\s*:param\s+(?P<type>[^:]+?)\s+\*{{0,2}}{name}\s*:"
_GOOGLE = r"^\s*\*{{0,2}}{name}\s*\((?P<type>[^)]*(?:\([^)]*\)[^)]*)*)\)\s*:"
_NUMPY = r"^\s*(?:\w+\s*,\s*)*{name}(?:\s*,\s*\w+)*\s+:\s*(?P<type>\S.*)$"
_STYLES = (_SPHINX_TYPE, _SPHINX_PARAM, _GOOGLE, _NUMPY)
_MARKUP = re.compile(r":[\w:]+:`~?([^`<]+?)`|``?([^`]+?)``?")
_REMARK = re.compile(r"\(?\b(optional|required|default\S*\b.*|defaults to.*)$", re.IGNORECASE)
_OF = re.compile(r"^(?:an?\s+)?(list|set|tuple|sequence|iterable|dict|array)s?\s+of\s+(.+?)s?$", re.IGNORECASE)
_CHOICES = re.compile(
    r"^(?:one of\s*)?[{(\[]?\s*((?:'[^']*'|\"[^\"]*\")(?:\s*(?:,|\||or)\s*(?:'[^']*'|\"[^\"]*\"))*)\s*[})\]]?$"
)
WORDS: dict[str, object] = {
    "string": str, "text": str, "integer": int, "boolean": bool, "number": int | float, "dictionary": dict,
    "mapping": dict, "sequence": list, "iterable": list, "array": list, "callable": collections.abc.Callable,
    "function": collections.abc.Callable, "none": None, "bytestring": bytes, "path": str, "filename": str,
}  # fmt: skip


def documented_types(function: types.FunctionType) -> dict[str, object]:
    """The type each parameter's documentation names, for those whose text can be read as one."""
    documents = [function.__doc__ or ""]
    if function.__name__ == "__init__":
        # A constructor is often documented on its class.
        owner = _owner(function)
        documents.append((owner.__doc__ or "") if owner is not None else "")
    found: dict[str, object] = {}
    for name in inspect.signature(function).parameters:
        for text in documents:
            stated = _stated(text, name)
            if stated is not None and (hint := _hint(stated, function)) is not None:
                found[name] = hint
                break
    return found


def _stated(text: str, name: str) -> str | None:
    if name not in text:
        return None
    for style in _STYLES:
        match = _pattern(style, name).search(text)
        if match:
            return match["type"].strip().rstrip(".")
    return None


@functools.lru_cache(maxsize=4_000)
def _pattern(style: str, name: str) -> re.Pattern[str]:
    return re.compile(style.format(name=re.escape(name)), re.MULTILINE)


def _hint(text: str, function: types.FunctionType) -> object | None:
    """A type written in words or as Python; None when part of it is neither."""
    text = _MARKUP.sub(lambda match: match[1] or match[2], text).strip()
    text = _REMARK.sub("", text).strip(" ,;")
    if choices := _CHOICES.match(text):
        return typing.Literal[tuple(re.findall(r"['\"]([^'\"]*)['\"]", choices[1]))]  # type: ignore[valid-type]
    parts = [part.strip() for part in re.split(r"\s+or\s+|\s*\|\s*|\s*/\s*|,\s*(?![^\[]*\])", text) if part.strip()]
    hints = [_one(part, function) for part in parts]
    if not hints or any(hint is None and part.lower() != "none" for hint, part in zip(hints, parts, strict=True)):
        return None
    joined: object = hints[0]
    for hint in hints[1:]:
        joined = typing.Union[joined, hint]  # type: ignore[valid-type]  # noqa: UP007 - None is no operand of |
    return joined


def _one(text: str, function: types.FunctionType) -> object | None:
    word = re.sub(r"^(an?|the)\s+", "", text, flags=re.IGNORECASE)
    if word.lower() in WORDS:
        return WORDS[word.lower()]
    if match := _OF.match(text):
        inner = _one(match[2], function)
        container = {"set": set, "dict": dict}.get(match[1].lower(), list)
        return None if inner is None or container is dict else container[inner]  # type: ignore[index]
    if not re.fullmatch(r"[\w.\[\], ]+", word) or word in ("True", "False") or word.isdigit():
        return None
    space = {**vars(collections.abc), **vars(typing), **vars(builtins), **function.__globals__}

    def holder() -> None: ...

    holder.__annotations__ = {"value": word}
    try:
        return typing.get_type_hints(holder, globalns=space)["value"]
    except Exception:  # noqa: BLE001 - prose is no type
        return None


def _owner(function: types.FunctionType) -> type | None:
    owner: object = types.SimpleNamespace(**function.__globals__)
    for name in function.__qualname__.split(".")[:-1]:
        owner = getattr(owner, name, None)
    return owner if isinstance(owner, type) else None

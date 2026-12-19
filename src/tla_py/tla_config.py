"""TLC configuration files (.cfg) as data: parse one, change it, write it back for TLC."""

import re
from dataclasses import dataclass, field

from tla_py.tla_values import TlaValueError, format_value, parse_value

TOKEN = re.compile(
    r'\s*(?:(?P<string>"(?:[^"\\]|\\.)*")|(?P<number>-?\d+)|(?P<word>[A-Za-z_]\w*)'
    r"|(?P<punct><-|<<|>>|\|->|:>|@@|\.\.|[\[\](){},=!]))"
)
COMMENT = re.compile(r"\(\*.*?\*\)|\\\*[^\n]*", re.DOTALL)
OPENERS = {"<<", "[", "(", "{"}
CLOSERS = {">>", "]", ")", "}"}
LIST_SECTIONS = {
    "INVARIANT": "invariants",
    "INVARIANTS": "invariants",
    "PROPERTY": "properties",
    "PROPERTIES": "properties",
    "CONSTRAINT": "constraints",
    "CONSTRAINTS": "constraints",
    "ACTION_CONSTRAINT": "action_constraints",
    "ACTION_CONSTRAINTS": "action_constraints",
    "POSTCONDITION": "postconditions",
    "POSTCONDITIONS": "postconditions",
}
NAME_SECTIONS = {
    "INIT": "init",
    "NEXT": "next",
    "SPECIFICATION": "specification",
    "SYMMETRY": "symmetry",
    "VIEW": "view",
    "ALIAS": "alias",
}
CONSTANT_SECTIONS = {"CONSTANT", "CONSTANTS"}
KEYWORDS = {*LIST_SECTIONS, *NAME_SECTIONS, *CONSTANT_SECTIONS, "CHECK_DEADLOCK"}


class ConfigError(ValueError):
    """The text is not a TLC configuration tla-py can read."""


@dataclass
class ModelConfig:
    """What a TLC configuration names: the spec, what to check, and the constants' values."""

    init: str | None = None
    next: str | None = None
    specification: str | None = None
    invariants: list[str] = field(default_factory=list)
    properties: list[str] = field(default_factory=list)
    constraints: list[str] = field(default_factory=list)
    action_constraints: list[str] = field(default_factory=list)
    postconditions: list[str] = field(default_factory=list)
    # A constant's value: an int, a string, a ModelValue, a frozenset of those, ...
    constants: dict[str, object] = field(default_factory=dict)
    # A constant replaced by a definition: Name <- Definition, or Name <- [Module] Definition.
    substitutions: dict[str, str] = field(default_factory=dict)
    symmetry: str | None = None
    view: str | None = None
    alias: str | None = None
    # None leaves TLC's default (check for deadlock).
    check_deadlock: bool | None = None

    def to_text(self) -> str:
        """Write the configuration in TLC's syntax."""
        lines = []
        for keyword, attribute in NAME_SECTIONS.items():
            if (name := getattr(self, attribute)) is not None:
                lines.append(f"{keyword} {name}")
        if self.constants or self.substitutions:
            lines.append("CONSTANTS")
            lines += [f"  {name} = {format_value(value)}" for name, value in self.constants.items()]
            lines += [f"  {name} <- {definition}" for name, definition in self.substitutions.items()]
        for keyword in ("INVARIANT", "PROPERTY", "CONSTRAINT", "ACTION_CONSTRAINT", "POSTCONDITION"):
            lines += [f"{keyword} {name}" for name in getattr(self, LIST_SECTIONS[keyword])]
        if self.check_deadlock is not None:
            lines.append(f"CHECK_DEADLOCK {'TRUE' if self.check_deadlock else 'FALSE'}")
        return "\n".join(lines) + "\n"


def parse_config(source: str) -> ModelConfig:
    """Read a TLC configuration file's text."""
    config = ModelConfig()
    for keyword, body in _sections(_tokenize(COMMENT.sub(" ", source))):
        if keyword in LIST_SECTIONS:
            getattr(config, LIST_SECTIONS[keyword]).extend(_names(keyword, body))
        elif keyword in NAME_SECTIONS:
            names = _names(keyword, body)
            if len(names) != 1:
                raise ConfigError(f"{keyword} takes one name, not {' '.join(body) or 'none'}")
            setattr(config, NAME_SECTIONS[keyword], names[0])
        elif keyword in CONSTANT_SECTIONS:
            _read_constants(config, body)
        elif body in (["TRUE"], ["FALSE"]):
            config.check_deadlock = body == ["TRUE"]
        else:
            raise ConfigError(f"CHECK_DEADLOCK takes TRUE or FALSE, not {' '.join(body) or 'nothing'}")
    return config


def _tokenize(text: str) -> list[str]:
    tokens = []
    position = 0
    text = text.rstrip()
    while position < len(text):
        match = TOKEN.match(text, position)
        if match is None:
            raise ConfigError(f"can't read the configuration at: {text[position : position + 60]}")
        tokens.append(match.group(match.lastgroup or ""))
        position = match.end()
    return tokens


def _sections(tokens: list[str]) -> list[tuple[str, list[str]]]:
    sections: list[tuple[str, list[str]]] = []
    depth = 0
    for token in tokens:
        if depth == 0 and token in KEYWORDS:
            sections.append((token, []))
            continue
        if not sections:
            raise ConfigError(f"the configuration starts with {token!r}, not a keyword such as INIT")
        depth += (token in OPENERS) - (token in CLOSERS)
        sections[-1][1].append(token)
    return sections


def _names(keyword: str, body: list[str]) -> list[str]:
    for token in body:
        if not re.fullmatch(r"[A-Za-z_]\w*", token):
            raise ConfigError(f"{keyword} lists names, not {token!r}")
    return body


def _read_constants(config: ModelConfig, body: list[str]) -> None:
    """Split Name = value and Name <- definition assignments; a value may span many tokens."""
    starts = [
        index for index in range(len(body) - 1) if body[index + 1] in ("=", "<-") and _depth_before(body, index) == 0
    ]
    if body and (not starts or starts[0] != 0):
        raise ConfigError(f"CONSTANTS expects Name = value, not {' '.join(body)}")
    for start, end in zip(starts, [*starts[1:], len(body)], strict=True):
        name, operator, value = body[start], body[start + 1], body[start + 2 : end]
        if not value:
            raise ConfigError(f"constant {name} has no value")
        if operator == "<-":
            config.substitutions[name] = " ".join(value).replace("[ ", "[").replace(" ]", "]")
            continue
        try:
            config.constants[name] = parse_value(" ".join(value))
        except TlaValueError as error:
            raise ConfigError(f"can't read the value of constant {name}: {error}") from error


def _depth_before(body: list[str], index: int) -> int:
    return sum((token in OPENERS) - (token in CLOSERS) for token in body[:index])

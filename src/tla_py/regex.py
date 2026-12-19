"""Compile a regular expression, read by CPython's own parser, to the node list PyLib's matcher runs.

Each node that matches one character becomes the set of characters it matches, found by running
CPython's compiled node on every character a model's str may hold, so classes, categories, flags
and case folding are CPython's by construction. The rest (groups, alternation, repeats, anchors)
is matched by PyLib in sre's backtracking order. A construct whose behaviour that order alone
doesn't fix (backreferences, lookaround, possessive repeats, a repeat whose body can match empty,
inline flags inside a group) is refused.
"""

import re
import re._compiler as compiler
import re._constants as constants
import re._parser as parser
from dataclasses import dataclass

from tla_py.errors import TranslationError
from tla_py.library import CONTROL_ESCAPES, string_literal

# Every character a model's str may hold.
UNIVERSE = [chr(code) for code in range(32, 127)] + list(CONTROL_ESCAPES)
SINGLE = {constants.LITERAL, constants.NOT_LITERAL, constants.IN, constants.ANY}
ANCHORS = {
    constants.AT_BEGINNING_STRING: "bos",
    constants.AT_END_STRING: "eos",
    constants.AT_BOUNDARY: "b",
    constants.AT_NON_BOUNDARY: "B",
}


@dataclass(frozen=True)
class Compiled:
    """A pattern as TLA+: the record PyLib matches with, and what a call needs to know statically."""

    tla: str
    groups: int
    names: dict[str, int]
    nullable: bool


def compile_pattern(pattern: str, flags: int, line: int) -> Compiled:
    if not isinstance(pattern, str):
        raise TranslationError(f"tla-py translates regular expressions over str only (line {line})")
    if flags & (re.LOCALE | re.DEBUG):
        raise TranslationError(f"tla-py doesn't translate re.LOCALE or re.DEBUG (line {line})")
    try:
        parsed = parser.parse(pattern, flags)
    except re.error as error:
        raise TranslationError(f"the pattern {pattern!r} doesn't compile: {error} (line {line})") from error
    state = parsed.state
    all_flags = flags | state.flags
    nodes, nullable = _nodes(parsed.data, state, all_flags, line)
    words = "{" + ", ".join(string_literal(c) for c in UNIVERSE if re.fullmatch(r"\w", c, all_flags & re.ASCII)) + "}"
    names = dict(state.groupdict)
    name_list = " @@ ".join(f"{string_literal(name)} :> {index}" for name, index in names.items())
    record = (
        f'[t |-> "pattern", nodes |-> {nodes}, groups |-> {state.groups - 1}, word |-> {words}, '
        f"names |-> {'(' + name_list + ')' if names else '<<>>'}]"
    )
    return Compiled(record, state.groups - 1, names, nullable)


def template(repl: str, compiled_pattern: re.Pattern[str], line: int) -> str:
    """A replacement string's pieces as TLA+: <<[lit |-> text], [g |-> index], ...>>."""
    try:
        pieces = parser.parse_template(repl, compiled_pattern)
    except (re.error, IndexError) as error:
        raise TranslationError(f"the replacement {repl!r} is invalid: {error} (line {line})") from error
    parts = []
    for piece in pieces:
        if isinstance(piece, str):
            if piece:
                parts.append(f'[k |-> "lit", lit |-> {string_literal(piece)}, g |-> 0]')
        else:
            parts.append(f'[k |-> "group", lit |-> "", g |-> {piece}]')
    return "<<" + ", ".join(parts) + ">>"


def _nodes(data: list, state: parser.State, flags: int, line: int) -> tuple[str, bool]:
    """The node list of a parsed sequence, and whether it can match the empty string."""
    out = []
    nullable = True
    for opcode, argument in data:
        node, empty = _node(opcode, argument, state, flags, line)
        out.extend(node)
        nullable = nullable and empty
    return "<<" + ", ".join(out) + ">>", nullable


def _node(opcode: object, argument: object, state: parser.State, flags: int, line: int) -> tuple[list[str], bool]:
    if opcode in SINGLE:
        return [f'[op |-> "c", cs |-> {_matching([(opcode, argument)], state, flags)}]'], False
    if opcode is constants.AT:
        if argument is constants.AT_BEGINNING:
            kind = "bol" if flags & re.MULTILINE else "bos"
        elif argument is constants.AT_END:
            kind = "eol" if flags & re.MULTILINE else "eosnl"
        elif argument in ANCHORS:
            kind = ANCHORS[argument]
        else:
            raise TranslationError(f"tla-py doesn't translate the anchor {argument} (line {line})")
        return [f'[op |-> "at", kind |-> "{kind}"]'], True
    if opcode is constants.SUBPATTERN:
        group, add_flags, del_flags, sub = argument
        if add_flags or del_flags:
            raise TranslationError(f"tla-py doesn't translate inline flags inside a group (line {line})")
        inner, empty = _nodes(sub.data, state, flags, line)
        body = inner[2:-2]
        if group is None:
            return ([body] if body else []), empty
        return [f'[op |-> "open", g |-> {group}]', *([body] if body else []), f'[op |-> "close", g |-> {group}]'], empty
    if opcode is constants.BRANCH:
        alternatives = [_nodes(branch.data, state, flags, line) for branch in argument[1]]
        listed = ", ".join(nodes for nodes, _empty in alternatives)
        return [f'[op |-> "alt", alts |-> <<{listed}>>]'], any(empty for _listed, empty in alternatives)
    if opcode in (constants.MAX_REPEAT, constants.MIN_REPEAT):
        low, high, sub = argument
        body, empty = _nodes(sub.data, state, flags, line)
        if empty:
            raise TranslationError(
                f"tla-py doesn't translate a repeat whose body can match the empty string (line {line})"
            )
        greedy = "TRUE" if opcode is constants.MAX_REPEAT else "FALSE"
        most = -1 if high == constants.MAXREPEAT else high
        return [f'[op |-> "rep", min |-> {low}, max |-> {most}, greedy |-> {greedy}, body |-> {body}, k |-> 0]'], (
            low == 0
        )
    raise TranslationError(f"tla-py doesn't translate the regular expression construct {opcode} (line {line})")


def _matching(data: list, state: parser.State, flags: int) -> str:
    """The set of characters a one-character node matches, by asking CPython for each one."""
    code = compiler.compile(parser.SubPattern(state, data), flags)
    chars = [char for char in UNIVERSE if code.fullmatch(char)]
    return "{" + ", ".join(string_literal(char) for char in chars) + "}"

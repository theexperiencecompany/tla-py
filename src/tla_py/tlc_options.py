"""TLC's command-line options: pick them out of tla-py's arguments, and decide which a Python model takes.

A TLA+ spec gets every option as TLC would. A Python model is checked through its translation, then
TLC's verdict is cross-checked against running the Python; options that would change what TLC prints
about the translation, or name things only the translation has, are refused with the reason.
"""

import os
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass


class TlcOptionError(ValueError):
    """A TLC option is missing its value, or doesn't apply to a Python model."""


def _always(_value: str) -> bool:
    return True


def _key_values(value: str) -> bool:
    return re.fullmatch(r"\w+=[^,]*(,\w+=[^,]*)*", value) is not None


def _dot_format(value: str) -> bool:
    return value.startswith("dot")


def _debugger_settings(value: str) -> bool:
    return re.fullmatch(r"(nosuspend|nohalt|port=\d+)(,(nosuspend|nohalt|port=\d+))*", value) is not None


@dataclass(frozen=True)
class Arity:
    """How many values follow an option: required ones, then optional ones each taken when it matches."""

    required: int = 0
    optional: tuple[Callable[[str], bool], ...] = ()


FLAG = Arity()
ONE = Arity(1)
TWO = Arity(2)
TLC_OPTIONS: dict[str, Arity] = {
    "-aril": ONE,
    "-checkpoint": ONE,
    "-cleanup": FLAG,
    "-config": ONE,
    "-continue": FLAG,
    "-coverage": ONE,
    "-deadlock": FLAG,
    "-debug": FLAG,
    "-debugger": Arity(0, (_debugger_settings,)),
    "-depth": ONE,
    "-dfid": ONE,
    "-difftrace": FLAG,
    # -dump [dot,colorize,...] file: the format is there when the first value starts with "dot".
    "-dump": Arity(0, (_dot_format, _always)),
    "-dumpTrace": TWO,
    "-fp": ONE,
    "-fpbits": ONE,
    "-fpmem": ONE,
    "-generate": Arity(0, (_key_values,)),
    "-generateSpecTE": Arity(0, (lambda value: value == "nomonolith",)),
    "-gzip": FLAG,
    "-inv": ONE,
    "-invlevel": ONE,
    "-lncheck": ONE,
    "-loadTrace": TWO,
    "-maxSetSize": ONE,
    "-messagesAsErrors": ONE,
    "-metadir": ONE,
    "-modelcheck": FLAG,
    "-noGenerateSpecTE": FLAG,
    "-noGenerateSpecTEBin": FLAG,
    "-noTE": FLAG,
    "-noTEBin": FLAG,
    "-nowarning": FLAG,
    "-postCondition": ONE,
    "-recover": ONE,
    "-seed": ONE,
    "-simulate": Arity(0, (_key_values,)),
    "-suppressMessages": ONE,
    "-teSpecOutDir": ONE,
    "-terse": FLAG,
    "-tool": FLAG,
    "-userFile": ONE,
    "-view": FLAG,
    "-workers": ONE,
}
# -dump takes its file even without a format; a lone optional slot can't say "required unless".
DUMP_FILE_REQUIRED = "-dump"

# Options a Python model passes to TLC as they are: they change neither the search's verdict nor what
# tla-py reads from TLC's output.
PYTHON_PASSED = frozenset(
    {
        "-aril",
        "-checkpoint",
        "-cleanup",
        "-debug",
        "-depth",
        "-dump",
        "-dumpTrace",
        "-fp",
        "-fpbits",
        "-fpmem",
        "-gzip",
        "-lncheck",
        "-maxSetSize",
        "-modelcheck",
        "-seed",
        "-terse",
        "-userFile",
    }
)
# Options tla-py already passes on every run of a translation.
PYTHON_ALREADY_SET = frozenset({"-noGenerateSpecTE", "-noTE", "-noGenerateSpecTEBin", "-noTEBin", "-nowarning"})
# Options that write files: two TLC runs racing would write the same file, so these run one TLC only.
WRITES_FILES = frozenset({"-dump", "-dumpTrace", "-userFile"})
SIMULATION = frozenset({"-simulate", "-generate"})
PYTHON_REFUSED = {
    "-config": "tla-py writes the configuration of a Python model itself",
    "-continue": "tla-py stops at the first broken rule to replay it on the real Python",
    "-coverage": "coverage counts lines of the generated TLA+, not of your Python",
    "-debugger": "the debugger steps through the generated TLA+, not your Python",
    "-dfid": "tla-py compares TLC's breadth-first verdict and state count with the Python search",
    "-difftrace": "tla-py prints the trace itself, from TLC's full states",
    "-generateSpecTE": "a trace exploration spec would be of the generated TLA+",
    "-inv": "an invariant in TLA+ would name the generated module's encoding; write it as a Python function",
    "-invlevel": "tla-py reads only rules your Python states",
    "-loadTrace": "a TLC trace file would be of the generated TLA+",
    "-messagesAsErrors": "tla-py reads TLC's verdict from its standard messages",
    "-metadir": "tla-py keeps TLC's working files with the generated module",
    "-postCondition": "a post-condition would name the generated module's operators",
    "-recover": "each run of a Python model translates it afresh, so there is no checkpoint to recover",
    "-suppressMessages": "tla-py reads TLC's verdict from its standard messages",
    "-teSpecOutDir": "a trace exploration spec would be of the generated TLA+",
    "-tool": "tla-py reads TLC's plain output, which -tool replaces",
    "-view": "tla-py reads TLC's full states to replay the trace",
}
EMIT_HINT = "write the translation with --emit-tla DIR and check DIR/TlaPyModel.tla to use it on the TLA+ itself"


@dataclass(frozen=True)
class TlcOption:
    """One TLC option as given, with its values."""

    name: str
    values: tuple[str, ...] = ()

    def arguments(self) -> list[str]:
        return [self.name, *self.values]


@dataclass(frozen=True)
class ModelTlcSettings:
    """How the TLC options given shape the TLC run of a Python model's translation."""

    # Passed to every TLC run of the translation.
    arguments: tuple[str, ...] = ()
    # Worker threads of the parallel run raced against the one-worker run, or of a simulation; None: default.
    workers: int | None = None
    # Run a single TLC with these arguments, no race: a simulation, or options that write files.
    is_single_run: bool = False
    # TLC samples random behaviours instead of searching every state.
    is_simulation: bool = False


# No TLC options: tla-py's own exhaustive search, raced as tlc_run.search describes.
DEFAULT_TLC_SETTINGS = ModelTlcSettings()


def split_tlc_options(arguments: Sequence[str]) -> tuple[list[TlcOption], list[str]]:
    """Take TLC's options (and their values) out of the arguments; the rest is for tla-py's own parser."""
    options: list[TlcOption] = []
    rest: list[str] = []
    position = 0
    while position < len(arguments):
        name = arguments[position]
        arity = TLC_OPTIONS.get(name)
        if arity is None:
            rest.append(name)
            position += 1
            continue
        position += 1
        required = arguments[position : position + arity.required]
        if len(required) < arity.required or any(value.startswith("-") for value in required):
            raise TlcOptionError(f"{name} takes {arity.required} value{'s' if arity.required > 1 else ''}")
        values = list(required)
        position += arity.required
        for accepts in arity.optional:
            if position < len(arguments) and not arguments[position].startswith("-") and accepts(arguments[position]):
                values.append(arguments[position])
                position += 1
        if name == DUMP_FILE_REQUIRED and (not values or (len(values) == 1 and _dot_format(values[0]))):
            raise TlcOptionError("-dump takes a file, after an optional dot format")
        options.append(TlcOption(name, tuple(values)))
    return options, rest


def for_python_model(options: Sequence[TlcOption], *, should_check_deadlock: bool) -> ModelTlcSettings:
    """Map TLC options onto a Python model's run, refusing any that would break the cross-check."""
    arguments: list[str] = []
    workers: int | None = None
    for option in options:
        if option.name in PYTHON_REFUSED:
            reason = PYTHON_REFUSED[option.name]
            raise TlcOptionError(f"{option.name} doesn't apply to a Python model: {reason}; {EMIT_HINT}")
        if option.name == "-deadlock":
            if should_check_deadlock:
                raise TlcOptionError("-deadlock turns deadlock checking off, and --check-deadlock turns it on")
        elif option.name == "-workers":
            workers = parse_workers(option.values[0])
        elif option.name in PYTHON_PASSED or option.name in SIMULATION:
            arguments += option.arguments()
        elif option.name not in PYTHON_ALREADY_SET:
            raise TlcOptionError(f"tla-py has no rule for {option.name} on a Python model")
    names = {option.name for option in options}
    is_simulation = bool(names & SIMULATION)
    return ModelTlcSettings(
        arguments=tuple(arguments),
        workers=workers,
        is_single_run=is_simulation or bool(names & WRITES_FILES),
        is_simulation=is_simulation,
    )


def parse_workers(value: str) -> int:
    """TLC's -workers value: a count, or auto for every core."""
    if value == "auto":
        return os.cpu_count() or 1
    if not value.isdigit() or int(value) < 1:
        raise TlcOptionError(f"-workers takes a positive count or auto, not {value}")
    return int(value)

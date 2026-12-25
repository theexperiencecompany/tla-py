"""Parse a TLA+ module with SANY, the official parser, through its XML exporter in the pinned TLC jar."""

import re
import subprocess
import tempfile
import xml.etree.ElementTree as ElementTree
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from tla_py.tlc_jar import find_jar
from tla_py.tlc_run import find_java

MODULE_HEADER = re.compile(r"^-{4,}\s*MODULE\s+(\w+)", re.MULTILINE)
# SANY's OpDeclNode kinds.
CONSTANT_KIND = "2"
VARIABLE_KIND = "3"


class TlaParseError(ValueError):
    """SANY could not parse the module; the message is what SANY printed."""


@dataclass(frozen=True)
class Definition:
    """An operator the module defines, with its number of parameters and its line."""

    name: str
    arity: int
    line: int


@dataclass(frozen=True)
class Module:
    """What a TLA+ module declares and defines, as SANY read it."""

    name: str
    extends: tuple[str, ...]
    constants: tuple[str, ...]
    variables: tuple[str, ...]
    definitions: tuple[Definition, ...]
    theorem_count: int
    assumption_count: int
    source: str


def parse_module(source: str, *, search_path: Sequence[Path] = ()) -> Module:
    """Parse a module's text; search_path holds folders where the modules it EXTENDS live."""
    header = MODULE_HEADER.search(source)
    if header is None:
        raise TlaParseError("the source has no ---- MODULE Name ---- line")
    name = header.group(1)
    with tempfile.TemporaryDirectory(prefix="tla-py-parse-") as scratch:
        module = Path(scratch) / f"{name}.tla"
        module.write_text(source)
        includes = [argument for folder in search_path for argument in ("-I", str(folder))]
        java = [find_java(), f"-Djava.io.tmpdir={scratch}", "-cp", str(find_jar())]
        command = [*java, "tla2sany.xml.XMLExporter", "-o", "-u", *includes, module.name]
        completed = subprocess.run(command, cwd=scratch, capture_output=True, text=True, check=False)
    start = completed.stdout.find("<?xml")
    if completed.returncode != 0 or start < 0:
        printed = (completed.stdout + completed.stderr).replace(scratch, ".")
        raise TlaParseError(f"SANY could not parse module {name}:\n{printed.strip()}")
    return _read(ElementTree.fromstring(completed.stdout[start:]), name, source)


def _read(root: ElementTree.Element, name: str, source: str) -> Module:
    entries = {}
    for entry in root.iter("entry"):
        node = next((child for child in entry if child.tag != "UID"), None)
        if node is not None:
            entries[entry.findtext("UID")] = node
    module = next((node for node in root.iter("ModuleNode") if node.findtext("uniquename") == name), None)
    if module is None:
        raise TlaParseError(f"SANY's output has no module {name}")

    def declared(tag: str) -> list[ElementTree.Element]:
        found = []
        for reference in module.findall(tag):
            node = entries.get(reference.findtext("UID"))
            if node is not None and node.findtext("location/filename") == name:
                found.append(node)
        return found

    declarations = declared("OpDeclNodeRef")
    definitions = tuple(
        Definition(node.findtext("uniquename") or "", int(node.findtext("arity") or 0), _line(node))
        for node in declared("UserDefinedOpKindRef")
    )
    return Module(
        name=name,
        extends=tuple(node.text or "" for node in module.findall("extends/uniquename")),
        constants=tuple(
            node.findtext("uniquename") or "" for node in declarations if node.findtext("kind") == CONSTANT_KIND
        ),
        variables=tuple(
            node.findtext("uniquename") or "" for node in declarations if node.findtext("kind") == VARIABLE_KIND
        ),
        definitions=definitions,
        theorem_count=len(declared("TheoremNodeRef")),
        assumption_count=len(declared("AssumeNodeRef")),
        source=source,
    )


def _line(node: ElementTree.Element) -> int:
    return int(node.findtext("location/line/begin") or 0)

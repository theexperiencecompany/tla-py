"""Let what a test hands the code in place of the outside world pause, as the real call would.

A mocked client or a fake loader answers without ever pausing, so no other task runs while the code waits for it, and
a race the real call opens never shows. When tests are run again (stage.py), each stand-in, an AsyncMock or an
async def the tests define, asks to pause before it does its work and once more before its answer is delivered.
"""

import ast
import contextlib
import functools
import importlib.abc
import importlib.machinery
import importlib.util
import sys
import types
from collections.abc import Awaitable, Callable, Iterator, Sequence
from pathlib import Path
from typing import Protocol
from unittest import mock

STAND_IN = "__tla_stand_in__"
STARTED = "__tla_started__"


class Pause(Protocol):
    """Awaited with a stand-in and its name, before its work and, with is_done, after it."""

    def __call__(self, stand_in: object, name: str, *, is_done: bool) -> Awaitable[None]: ...


_pause: Pause | None = None


def stand_in(function: Callable[..., Awaitable[object]]) -> Callable[..., Awaitable[object]]:
    """An async def of the tests, which pauses while the tests are run again."""

    @functools.wraps(function)
    async def answer(*arguments: object, **keywords: object) -> object:
        if _pause is None:
            return await function(*arguments, **keywords)
        await _pause(answer, function.__name__, is_done=False)
        result = await function(*arguments, **keywords)
        await _pause(answer, function.__name__, is_done=True)
        return result

    return answer


async def started(name: str) -> None:
    """The first line of every async generator of the tests, as no wrapper can stand for one."""
    if _pause is not None:
        await _pause(None, name, is_done=False)


@contextlib.contextmanager
def pausing(pause: Pause) -> Iterator[None]:
    """Make every stand-in ask this pause first while the block runs."""
    global _pause
    outer, _pause = _pause, pause
    # The mock package on PyPI has a copy of its own.
    modules = [mock, *(module for name in ("mock.mock",) if (module := sys.modules.get(name)) is not None)]
    kinds = {module.AsyncMockMixin: module.AsyncMockMixin._execute_mock_call for module in modules}  # type: ignore[attr-defined]
    for kind, execute in kinds.items():
        kind._execute_mock_call = _pausing_mock(execute, pause)
    try:
        yield
    finally:
        _pause = outer
        for kind, execute in kinds.items():
            kind._execute_mock_call = execute


def _pausing_mock(execute: Callable[..., Awaitable[object]], pause: Pause) -> Callable[..., Awaitable[object]]:
    async def pausing_execute(self: mock.AsyncMock, /, *arguments: object, **keywords: object) -> object:
        name = f"a mock's {self._mock_name}" if self._mock_name else "a mock"
        await pause(self, name, is_done=False)
        result = await execute(self, *arguments, **keywords)
        await pause(self, name, is_done=True)
        return result

    return pausing_execute


class StandInFinder(importlib.abc.MetaPathFinder):
    """Imports the tests' own files with each async def in them made a stand-in, but for the tests and fixtures."""

    def __init__(self, folders: Sequence[Path], left_alone: Sequence[Path]) -> None:
        self.folders = [folder.resolve() for folder in folders]
        self.left_alone = {path.resolve() for path in left_alone}
        # The files it imported, by the name their code objects carry.
        self.files: set[str] = set()

    def find_spec(
        self, fullname: str, path: Sequence[str] | None, target: types.ModuleType | None = None
    ) -> importlib.machinery.ModuleSpec | None:
        spec = importlib.machinery.PathFinder.find_spec(fullname, path, target) or _by_file(fullname, path)
        if spec is None or spec.origin is None or not isinstance(spec.loader, importlib.machinery.SourceFileLoader):
            return None
        origin = Path(spec.origin).resolve()
        if origin in self.left_alone or not any(origin.is_relative_to(folder) for folder in self.folders):
            return None
        self.files.add(spec.origin)
        spec.loader = _StandInLoader(fullname, spec.origin)
        return spec


def _by_file(fullname: str, path: Sequence[str] | None) -> importlib.machinery.ModuleSpec | None:
    """The file a whole dotted name means under a folder, as pytest's importlib mode asks for one."""
    for folder in path or ():
        file = Path(folder, *fullname.split(".")).with_suffix(".py")
        if file.is_file():
            return importlib.util.spec_from_file_location(fullname, file)
    return None


class _StandInLoader(importlib.machinery.SourceFileLoader):
    def get_code(self, fullname: str) -> types.CodeType:
        # Never from a bytecode file, which holds the code as it was written.
        path = self.get_filename(fullname)
        return self.source_to_code(self.get_data(path), path)

    def source_to_code(  # type: ignore[override]
        self, data: bytes, path: str, *, _optimize: int = -1
    ) -> types.CodeType:
        tree = _Marker().visit(ast.parse(data, path))
        names = f"from {__name__} import stand_in as {STAND_IN}, started as {STARTED}"
        first = next((at for at, node in enumerate(tree.body) if not _is_header(node)), len(tree.body))
        tree.body[first:first] = ast.parse(names).body
        return compile(ast.fix_missing_locations(tree), path, "exec", dont_inherit=True, optimize=_optimize)


class _Marker(ast.NodeTransformer):
    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
        self.generic_visit(node)
        if node.name.startswith("test") or any("fixture" in ast.dump(item) for item in node.decorator_list):
            return node
        if _is_generator(node):
            waits = ast.Await(ast.Call(ast.Name(STARTED, ast.Load()), [ast.Constant(node.name)], []))
            node.body.insert(int(_is_header(node.body[0])), ast.copy_location(ast.Expr(waits), node))
        else:
            node.decorator_list.append(ast.copy_location(ast.Name(STAND_IN, ast.Load()), node))
        return node


def _is_generator(function: ast.AsyncFunctionDef) -> bool:
    """Whether it yields itself, and not a function inside it."""
    pending: list[ast.AST] = list(function.body)
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Yield):
            return True
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda | ast.ClassDef):
            pending += ast.iter_child_nodes(node)
    return False


def _is_header(node: ast.stmt) -> bool:
    """A docstring or a __future__ import, which must stay first."""
    is_text = isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    return is_text or (isinstance(node, ast.ImportFrom) and node.module == "__future__")

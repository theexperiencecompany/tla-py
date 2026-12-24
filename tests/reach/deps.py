"""Install what one package's tests need into a folder of their own, so the scored environment stays as it is.

Usage: python -m tests.reach.deps UV TREE TARGET PACKAGE   (needs network; building a dependency runs its code)
"""

import configparser
import importlib.metadata
import re
import subprocess
import sys
import tomllib
from collections.abc import Iterator
from pathlib import Path

ALWAYS = ("pytest", "pytest-timeout")
TEST_GROUP = re.compile(r"^(tests?|testing|dev|develop|ci)([-_].*)?$|[-_]tests?$", re.IGNORECASE)
# Linters, documentation and release tools: no test imports them.
NEVER = re.compile(r"^(ruff|black|flake8.*|pylint|mypy|pyright|isort|pre-commit|sphinx.*|mkdocs.*|twine|tox|nox)$")
SECONDS = 420


def requirements(tree: Path, package: str) -> Iterator[str]:
    """Everything the project says its tests or its development need."""
    for required in importlib.metadata.requires(package) or []:
        wanted, _, marker = required.partition(";")
        extra = re.search(r"""extra\s*==\s*["']([^"']+)""", marker)
        if extra and TEST_GROUP.search(extra[1]):
            yield wanted
    if (project := tree / "pyproject.toml").is_file():
        data = tomllib.loads(project.read_text())
        groups = {**data.get("project", {}).get("optional-dependencies", {}), **data.get("dependency-groups", {})}
        for name, items in groups.items():
            if TEST_GROUP.search(name):
                yield from (item for item in items if isinstance(item, str))
        tool = data.get("tool", {})
        yield from tool.get("uv", {}).get("dev-dependencies", [])
        poetry = tool.get("poetry", {})
        yield from poetry.get("dev-dependencies", {})
        for name, group in poetry.get("group", {}).items():
            if TEST_GROUP.search(name):
                yield from group.get("dependencies", {})
    files = [*tree.glob("*.txt"), *tree.glob("requirements*/*.txt"), *tree.glob("test*/*.txt")]
    for file in files:
        named = str(file.relative_to(tree))
        if re.search("requirement|constraint", named) and re.search("test|dev", named):
            yield from file.read_text(errors="replace").splitlines()
    if (tox := tree / "tox.ini").is_file():
        config = configparser.ConfigParser(interpolation=None)
        config.read(tox)
        for line in config.get("testenv", "deps", fallback="").splitlines():
            # A line for one environment only starts with its name: "py38: tornado".
            yield re.sub(r"^[\w,{}!-]+:\s+", "", line)


def cleaned(lines: Iterator[str]) -> list[str]:
    found = {}
    for line in lines:
        wanted = line.split(" #")[0].strip()
        name = re.match(r"[A-Za-z0-9][\w.-]*", wanted)
        if not name or wanted.startswith(("git+", "http")) or "://" in wanted or "{" in wanted:
            continue
        if name[0].lower() != "python" and not NEVER.match(name[0].lower()):
            found[wanted] = None
    return list(found)


def install(uv: str, target: str, wanted: list[str]) -> bool:
    command = [uv, "pip", "install", "-q", "--python", sys.executable, "--target", target, *wanted]
    try:
        return subprocess.run(command, check=False, timeout=SECONDS).returncode == 0  # noqa: S603
    except subprocess.TimeoutExpired:
        return False


def main() -> None:
    uv, tree, target, package = sys.argv[1:]
    wanted = cleaned(requirements(Path(tree), package))
    if not install(uv, target, [*ALWAYS, *wanted]):
        # One that can't be had must not take the others with it.
        install(uv, target, list(ALWAYS))
        failed = [item for item in wanted if not install(uv, target, [item])]
        print(f"{package}: could not install {failed}")


if __name__ == "__main__":
    main()

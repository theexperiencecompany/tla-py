"""Get each package's own tests, once: from its sdist, else from the GitHub tag of the same version.

Usage: python -m tests.reach.fetch OUTPUT_DIR PACKAGE...   (run by a python that has the packages; needs network)
Writes OUTPUT_DIR/PACKAGE/source.json (where they came from, or why there are none) and OUTPUT_DIR/PACKAGE/tree,
the archive without the package's own source, so that the tests import the installed package.
"""

import importlib.metadata
import json
import re
import shutil
import sys
import sysconfig
import tarfile
import urllib.request
from collections.abc import Iterator
from pathlib import Path, PurePosixPath

from tests.reach.measure import NOT_PUBLIC

ARCHIVE_BYTES = 500_000_000
FILE_BYTES = 10_000_000
TEST_FILE = re.compile(r"(^test_.*|.*_test)\.py$")
TEST_FOLDERS = {"tests", "test", "testing"}
NOT_TESTS = {
    "bench",
    "benchmarks",
    "benchmark",
    "examples",
    "example",
    "docs",
    "doc",
    "vendor",
    "_vendor",
    "node_modules",
}
SOURCE_ROOTS = {"", "src", "lib", "python", "py"}
TAGS = ("v{v}", "{v}", "{name}-{v}", "{name}-v{v}", "{under}-v{v}", "release-{v}", "rel_{snake}", "{name}_{v}")


def main() -> None:
    out = Path(sys.argv[1]).resolve()
    for name in sys.argv[2:]:
        folder = out / name
        if (folder / "source.json").exists():
            continue
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        try:
            found = fetch(name, folder)
        except Exception as error:  # noqa: BLE001 - one package's archive must not stop the others
            found = {"paths": [], "why": f"fetching failed: {type(error).__name__}: {error}"[:200]}
        (folder / "source.json").write_text(json.dumps(found, indent=1))
        print(name, found.get("source") or found["why"], flush=True)


def fetch(name: str, folder: Path) -> dict[str, object]:
    version = importlib.metadata.version(name)
    installed = {str(file) for file in importlib.metadata.files(name) or [] if str(file).endswith(".py")}
    release = json.load(_open(f"https://pypi.org/pypi/{name}/{version}/json"))
    why = []
    for url in archives(name, version, release, why):
        shutil.rmtree(folder / "tree", ignore_errors=True)
        archive = folder / "archive"
        try:
            if not _download(url, archive):
                continue
            _extract(archive, url, folder / "tree", name)
            _make_readable(folder / "tree")
        finally:
            archive.unlink(missing_ok=True)
        _remove_source(folder / "tree", {file for file in installed if not NOT_PUBLIC.search(file)})
        if paths := test_paths(folder / "tree", installed):
            return {"source": url, "paths": paths, "inside": inside(folder / "tree", paths, installed)}
        why.append(f"no test files in {url.rsplit('/', 1)[-1]}")
    shutil.rmtree(folder / "tree", ignore_errors=True)
    return {"paths": [], "why": "; ".join(why) or "no sdist and no GitHub link"}


def archives(name: str, version: str, release: dict[str, object], why: list[str]) -> Iterator[str]:
    """The sdist first, then the first tag of the version that the project's GitHub repository has."""
    sdists = [item["url"] for item in release["urls"] if item["packagetype"] == "sdist"]  # type: ignore[attr-defined]
    if sdists:
        yield sdists[0]
    else:
        why.append("no sdist")
    repository = github_repository(release["info"])  # type: ignore[arg-type]
    if repository is None:
        why.append("no GitHub link")
        return
    names = {"v": version, "name": name, "under": name.replace("-", "_"), "snake": version.replace(".", "_")}
    for pattern in TAGS:
        url = f"https://codeload.github.com/{repository}/tar.gz/refs/tags/{pattern.format(**names)}"
        try:
            _open(urllib.request.Request(url, method="HEAD"))
        except OSError:
            continue
        yield url
        return
    why.append(f"no tag for {version} in {repository}")


def github_repository(info: dict[str, object]) -> str | None:
    links: dict[str, str] = info.get("project_urls") or {}  # type: ignore[assignment]
    first = [url for key, url in links.items() if re.search("source|repo|code|github", key, re.IGNORECASE)]
    for url in (*first, *links.values(), str(info.get("home_page") or "")):
        found = re.search(r"github\.com/([\w.-]+)/([\w.-]+)", url)
        if found and found[1] != "sponsors":
            return f"{found[1]}/{found[2].removesuffix('.git')}"
    return None


def _open(request: str | urllib.request.Request) -> object:
    return urllib.request.urlopen(request, timeout=60)  # noqa: S310


def _download(url: str, to: Path) -> bool:
    size = 0
    with _open(url) as response, to.open("wb") as file:  # type: ignore[attr-defined]
        while part := response.read(1 << 20):
            size += len(part)
            if size > ARCHIVE_BYTES:
                return False
            file.write(part)
    return True


def _extract(archive: Path, url: str, tree: Path, name: str) -> None:
    """Unpack without the archive's top folder; of a repository of many packages, only this one's folder."""
    tree.mkdir()
    if url.endswith(".zip"):
        shutil.unpack_archive(archive, tree, "zip")
        (top,) = tree.iterdir()
        for item in top.iterdir():
            item.rename(tree / item.name)
        return
    with tarfile.open(archive) as tar:
        members = [member for member in tar.getmembers() if member.size <= FILE_BYTES and "/" in member.name]
        for member in members:
            member.name = member.name.split("/", 1)[1]
        prefix = _project_folder(tar, members, name)
        for member in members:
            if member.name.startswith(prefix):
                member.name = member.name.removeprefix(prefix)
                try:
                    tar.extract(member, tree, filter="data")
                except tarfile.FilterError:
                    continue


def _make_readable(tree: Path) -> None:
    """The tests run as another user than this one; some archives hold files only their owner may read."""
    for item in tree.rglob("*"):
        if not item.is_symlink():
            item.chmod(item.stat().st_mode | (0o755 if item.is_dir() else 0o644))


def _project_folder(tar: tarfile.TarFile, members: list[tarfile.TarInfo], name: str) -> str:
    wanted = re.compile(rf"""^\s*name\s*=\s*["']{re.sub("[-_.]+", "[-_.]+", name)}["']""", re.MULTILINE | re.IGNORECASE)
    found = [
        member.name
        for member in members
        if member.isfile()
        and PurePosixPath(member.name).name in ("pyproject.toml", "setup.py", "setup.cfg")
        and (held := tar.extractfile(member)) is not None
        and wanted.search(held.read().decode("utf-8", "replace").replace("name=", "name ="))
    ]
    folder = min((str(PurePosixPath(item).parent) for item in found), key=len, default=".")
    return "" if folder == "." else f"{folder}/"


def _remove_source(tree: Path, installed: set[str]) -> None:
    """Delete the package's own modules, so that importing it can only find the installed one."""
    for file in list(tree.rglob("*.py")):
        parts = file.relative_to(tree).parts
        for start in range(len(parts)):
            prefix, rest = parts[:start], "/".join(parts[start:])
            is_root = "/".join(prefix) in SOURCE_ROOTS
            if rest in installed and (is_root or (len(parts) - start > 1 and not TEST_FOLDERS & set(prefix))):
                file.unlink()
                break


def inside(tree: Path, paths: list[str], installed: set[str]) -> dict[str, str]:
    """The installed packages some of the test paths lie in, and the folder of the tree that holds each one's."""
    found = {}
    for path in paths:
        parts = PurePosixPath(path).parts
        start = 1 if parts[0] in SOURCE_ROOTS else 0
        package = parts[start] if len(parts) > start + 1 else ""
        if f"{package}/__init__.py" in installed:
            folder = PurePosixPath(*parts[: start + 1])
            found[package] = str(folder)
            # pytest names a test module by the packages above it, so those stay packages, with nothing in them.
            for depth in range(start + 1, len(parts)):
                if (marker := tree.joinpath(*parts[:depth]) / "__init__.py").parent.is_dir():
                    marker.touch()
    return found


def test_paths(tree: Path, installed: set[str]) -> list[str]:
    """What to give pytest: the test folders, or the installed ones for tests that ship inside the package."""
    found: set[PurePosixPath] = set()
    for file in tree.rglob("*.py"):
        relative = PurePosixPath(file.relative_to(tree).as_posix())
        if not TEST_FILE.match(relative.name) or NOT_TESTS & set(relative.parts[:-1]):
            continue
        outer = next((index for index, part in enumerate(relative.parts[:-1]) if part in TEST_FOLDERS), None)
        found.add(relative if outer is None else PurePosixPath(*relative.parts[: outer + 1]))
    site_packages = Path(sysconfig.get_path("purelib"))
    paths = set()
    for path in found:
        # Tests inside the package import their neighbours relatively, which works where it is installed.
        inside = str(path).removeprefix("src/")
        is_installed = any(item == inside or item.startswith(f"{inside}/") for item in installed)
        paths.add(str(site_packages / inside) if is_installed else str(path))
    return sorted(path for path in paths if not any(path.startswith(f"{other}/") for other in paths))


if __name__ == "__main__":
    main()

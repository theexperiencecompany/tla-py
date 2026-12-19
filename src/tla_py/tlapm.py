"""Prove TLA+ modules with the official TLAPM, a pinned release downloaded and checksum-verified on first use."""

import os
import platform
import re
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from tla_py.release_cache import ReleaseError, cache_dir, download

# Upstream publishes TLAPM 1.6 only as a rolling pre-release, rebuilt from main; this pins one build.
TLAPM_VERSION = "1.6.0-pre"
TLAPM_BUILD = "342a744"
TLAPM_URL = (
    f"https://github.com/tlaplus/tlapm/releases/download/{TLAPM_VERSION}/tlapm-{TLAPM_VERSION}-{{platform}}.tar.gz"
)
TLAPM_SHA256 = {
    "arm64-darwin": "e7d0470119585ab0733e5da73cf62cf1344ce2481181bc8b0a201bd55f56b890",
    "x86_64-linux-gnu": "69f4850885ec9bbdb99c2e0947d945d2defccc0a26aef2d66ee73500188a37a7",
    "aarch64-linux-gnu": "64488ac502aa81611611dfdd0fa8b435c257e13ab657aa4fc28d72bcf34f6179",
}
TLAPM_ENVIRONMENT_VARIABLE = "TLA_PY_TLAPM"
EXIT_UNSUPPORTED = 1
EXIT_TOOL_FAILED = 5

# The tlapm options TLA-ts documents, with the number of values each takes.
TLAPM_OPTIONS: dict[str, int] = {
    "--threads": 1,
    "--method": 1,
    "--solver": 1,
    "--smt-logic": 1,
    "--stretch": 1,
    "-I": 1,
    "-k": 0,
    "-N": 0,
    "--noproving": 0,
    "--summary": 0,
    "--strict": 0,
    "--toolbox": 2,
    "--line": 1,
    "--printallobs": 0,
    "--cache-dir": 1,
    "--nofp": 0,
    "--nofpl": 2,
    "--safefp": 0,
    "--cleanfp": 0,
    "--usefp": 1,
    "--noflatten": 0,
    "--debug": 1,
    "--version": 0,
}
MESSAGE = re.compile(r"@!!BEGIN\n(.*?)@!!END", re.DOTALL)
MISSING = re.compile(r"^Missing proof at ", re.MULTILINE)
OMITTED = re.compile(r"^Omitted proof at ", re.MULTILINE)


class TlapmError(ReleaseError):
    """TLAPM could not be found, downloaded or run."""


class ObligationStatus(StrEnum):
    PROVED = "proved"
    TRIVIAL = "trivial"
    FAILED = "failed"
    # tlapm stopped before deciding it, or reported a status of its own.
    UNDECIDED = "undecided"


@dataclass(frozen=True)
class Obligation:
    """One formula a backend had to show: where it is, and what became of it."""

    id: int
    location: str
    text: str | None
    status: ObligationStatus
    # The backend that proved it, for a proved obligation.
    prover: str | None = None
    # Each backend's answer, for a failed obligation: "smt answered timeout, zenon answered false".
    reason: str | None = None


@dataclass(frozen=True)
class ProveResult:
    """Every obligation of the module, and the proof steps it lacks or omits."""

    obligations: tuple[Obligation, ...]
    missing_proof_count: int
    omitted_proof_count: int
    exit_code: int
    output: str


def main(arguments: Sequence[str]) -> int:
    """tla-py tlapm [options] Module.tla ...: run TLAPM with TLA-ts's documented options; return its exit code."""
    options, modules, unsupported = _split(arguments)
    if unsupported:
        print(f"tla-py tlapm does not support the tlapm option {unsupported}")
        return EXIT_UNSUPPORTED
    if options == ["--version"]:
        print(f"tlapm {TLAPM_VERSION} (build {TLAPM_BUILD})")
        return 0
    if not modules:
        print("usage: tla-py tlapm [options] Module.tla ...")
        return EXIT_UNSUPPORTED
    try:
        binary = find_tlapm()
    except ReleaseError as error:
        print(f"tla-py couldn't get TLAPM: {error}")
        return EXIT_TOOL_FAILED
    return subprocess.run([str(binary), *options, *modules], check=False).returncode


def prove(
    source: "str | Path",
    *,
    workers: int = 1,
    options: Sequence[str] = (),
    on_obligation: Callable[[Obligation], None] | None = None,
) -> ProveResult:
    """Check the proofs of a TLA+ module with TLAPM: source is the module's text or a path to its .tla file."""
    with tempfile.TemporaryDirectory(prefix="tla-py-prove-") as scratch:
        directory = Path(scratch)
        if isinstance(source, Path):
            module = source.resolve()
        else:
            header = re.search(r"^-{4,}\s*MODULE\s+(\w+)", source, re.MULTILINE)
            if header is None:
                raise ValueError("the source has no ---- MODULE Name ---- line")
            module = directory / f"{header.group(1)}.tla"
            module.write_text(source)
        command = [
            str(find_tlapm()),
            "--toolbox",
            "0",
            "0",
            "--strict",
            "--threads",
            str(workers),
            "--cache-dir",
            str(directory / "cache"),
            *options,
            module.name,
        ]
        completed = subprocess.run(command, cwd=module.parent, capture_output=True, text=True, check=False)
    obligations = _obligations(completed.stderr + completed.stdout)
    if on_obligation is not None:
        for obligation in obligations:
            on_obligation(obligation)
    output = completed.stdout + completed.stderr
    return ProveResult(
        tuple(obligations), len(MISSING.findall(output)), len(OMITTED.findall(output)), completed.returncode, output
    )


def find_tlapm() -> Path:
    """TLA_PY_TLAPM if set, else the pinned release for this platform, downloaded and unpacked the first time."""
    configured = os.environ.get(TLAPM_ENVIRONMENT_VARIABLE)
    if configured:
        binary = Path(configured)
        if not binary.is_file():
            raise TlapmError(f"{TLAPM_ENVIRONMENT_VARIABLE} points at {binary}, which is not a file")
        return binary
    target = release_platform()
    home = cache_dir() / f"tlapm-{TLAPM_VERSION}-{TLAPM_BUILD}-{target}"
    binary = home / "tlapm" / "bin" / "tlapm"
    if not binary.is_file():
        _install(target, home)
    return binary


def release_platform() -> str:
    """The name of this platform's TLAPM release; fails loud where upstream publishes none."""
    machine = platform.machine().lower()
    names = {
        ("darwin", "arm64"): "arm64-darwin",
        ("linux", "x86_64"): "x86_64-linux-gnu",
        ("linux", "amd64"): "x86_64-linux-gnu",
        ("linux", "aarch64"): "aarch64-linux-gnu",
        ("linux", "arm64"): "aarch64-linux-gnu",
    }
    name = names.get((sys.platform, machine))
    if name is None:
        published = ", ".join(sorted(TLAPM_SHA256))
        raise TlapmError(
            f"TLAPM publishes no release for {sys.platform} on {machine} (only {published}); "
            f"install tlapm yourself and point {TLAPM_ENVIRONMENT_VARIABLE} at its binary"
        )
    return name


def _install(target: str, home: Path) -> None:
    archive = home.with_name(home.name + ".tar.gz")
    if not archive.is_file():
        try:
            download(TLAPM_URL.format(platform=target), archive, expected_sha256=TLAPM_SHA256[target])
        except ReleaseError as error:
            raise TlapmError(
                f"{error}. Upstream rebuilds its {TLAPM_VERSION} release in place, so the build tla-py "
                f"pins ({TLAPM_BUILD}) is gone; upgrade tla-py, or point {TLAPM_ENVIRONMENT_VARIABLE} "
                "at a tlapm you installed"
            ) from error
    unpacking = Path(tempfile.mkdtemp(dir=home.parent, prefix=home.name + ".partial-"))
    with tarfile.open(archive) as bundle:
        bundle.extractall(unpacking, filter="data")
    if not (unpacking / "tlapm" / "bin" / "tlapm").is_file():
        raise TlapmError(f"{archive} holds no tlapm/bin/tlapm")
    unpacking.replace(home)
    archive.unlink()


def _split(arguments: Sequence[str]) -> tuple[list[str], list[str], str | None]:
    """Options with their values, the modules, and the first option TLA-ts doesn't document (if any)."""
    options: list[str] = []
    modules: list[str] = []
    position = 0
    while position < len(arguments):
        argument = arguments[position]
        if not argument.startswith("-"):
            modules.append(argument)
            position += 1
            continue
        if argument not in TLAPM_OPTIONS:
            return options, modules, argument
        count = TLAPM_OPTIONS[argument]
        options += arguments[position : position + 1 + count]
        position += 1 + count
    return options, modules, None


def _obligations(output: str) -> list[Obligation]:
    """Read tlapm's toolbox messages: each obligation's last status, and every backend's failed answer."""
    found: dict[int, Obligation] = {}
    answers: dict[int, list[str]] = {}
    for message in MESSAGE.findall(output):
        fields = _fields(message)
        if fields.get("type") != "obligation":
            continue
        number = int(fields["id"])
        status = fields.get("status", "")
        prover = fields.get("prover")
        if status == "failed" and prover:
            answers.setdefault(number, []).append(f"{prover} answered {fields.get('reason', 'unknown')}")
        known = {member.value for member in ObligationStatus}
        found[number] = Obligation(
            id=number,
            location=fields.get("loc", ""),
            text=fields.get("obl") or (found[number].text if number in found else None),
            status=ObligationStatus(status) if status in known else ObligationStatus.UNDECIDED,
            prover=prover if status == "proved" else None,
            reason=", ".join(answers.get(number, [])) if status == "failed" else None,
        )
    return [found[number] for number in sorted(found)]


def _fields(message: str) -> dict[str, str]:
    """Split one toolbox message into its fields; obl runs over several lines up to the end."""
    fields: dict[str, str] = {}
    lines = message.split("\n")
    for index, line in enumerate(lines):
        if not line.startswith("@!!"):
            continue
        key, _colon, value = line[3:].partition(":")
        if key == "obl":
            fields[key] = "\n".join(lines[index + 1 :]).strip()
            break
        fields[key] = value
    return fields

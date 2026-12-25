"""Shared by every test."""

import subprocess
import sys
from pathlib import Path

import pytest

from tla_py.outside import forgetting_imports


@pytest.fixture(autouse=True)
def _own_modules():
    """Forget the modules a test writes and loads: the next test may write another by the same name."""
    with forgetting_imports():
        yield


@pytest.fixture
def project(tmp_path: Path):
    """Write files, run tla-py on them in a process of its own, as pytest can't run inside pytest."""

    def run(files: dict[str, str], *arguments: str, first: str = "") -> tuple[int, str]:
        for name, text in files.items():
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        command = [sys.executable, "-c", f"{first}\nfrom tla_py.cli import main; main()", *arguments]
        ended = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, timeout=60)  # noqa: S603
        return ended.returncode, ended.stdout + ended.stderr

    return run

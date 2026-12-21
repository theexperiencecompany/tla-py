"""A TLC search already run on the same files and options is read back, never rerun; any change reruns it."""

import dataclasses
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tla_py import tlc, tlc_cache
from tla_py.model import load_model
from tla_py.release_cache import CACHE_ENVIRONMENT_VARIABLE
from tla_py.tlc import TlcError, run_tlc
from tla_py.tlc_jar import JAR_ENVIRONMENT_VARIABLE, find_jar
from tla_py.tlc_options import ModelTlcSettings
from tla_py.translate import translate
from tla_py.verdict import Outcome

DEPOSIT = Path(__file__).parents[1] / "examples" / "deposit.py"
SETTINGS = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 10_000}


@pytest.fixture
def searches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """An empty cache; returns the directories TLC really searched, one per run."""
    monkeypatch.setenv(JAR_ENVIRONMENT_VARIABLE, str(find_jar()))
    monkeypatch.setenv(CACHE_ENVIRONMENT_VARIABLE, str(tmp_path / "cache"))
    monkeypatch.delenv(tlc_cache.CACHE_ENVIRONMENT_VARIABLE, raising=False)
    started: list[Path] = []
    search = tlc.search

    def recording(java: str, directory: Path, settings: ModelTlcSettings) -> tuple[str, dict[str, float]]:
        started.append(directory)
        return search(java, directory, settings)

    monkeypatch.setattr(tlc, "search", recording)
    return started


def test_an_unchanged_model_reads_tlc_output_back(searches: list[Path], tmp_path: Path):
    model = load_model(DEPOSIT)
    spec = translate(model, **SETTINGS)
    first = run_tlc(model, spec, is_strict_throws=False, workdir=tmp_path / "first")
    second = run_tlc(model, spec, is_strict_throws=False, workdir=tmp_path / "second")
    assert searches == [tmp_path / "first"]
    assert second.result == first.result
    assert second.result.outcome is Outcome.INVARIANT
    assert second.phases == {}


def test_a_changed_module_runs_tlc_again(searches: list[Path], tmp_path: Path):
    model = load_model(DEPOSIT)
    spec = translate(model, **SETTINGS)
    run_tlc(model, spec, is_strict_throws=False, workdir=tmp_path / "first")
    changed = dataclasses.replace(spec, module=spec.module.replace("\n====", "\n\\* changed\n===="))
    assert changed.module != spec.module
    run_tlc(model, changed, is_strict_throws=False, workdir=tmp_path / "second")
    assert searches == [tmp_path / "first", tmp_path / "second"]


def test_changed_tlc_options_run_tlc_again(searches: list[Path], tmp_path: Path):
    model = load_model(DEPOSIT)
    spec = translate(model, **SETTINGS)
    run_tlc(model, spec, is_strict_throws=False, workdir=tmp_path / "first")
    settings = ModelTlcSettings(arguments=("-fp", "3"))
    run_tlc(model, spec, is_strict_throws=False, workdir=tmp_path / "second", settings=settings)
    assert searches == [tmp_path / "first", tmp_path / "second"]


def test_the_cache_turned_off_always_runs_tlc(searches: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(tlc_cache.CACHE_ENVIRONMENT_VARIABLE, "0")
    model = load_model(DEPOSIT)
    spec = translate(model, **SETTINGS)
    run_tlc(model, spec, is_strict_throws=False, workdir=tmp_path / "first")
    run_tlc(model, spec, is_strict_throws=False, workdir=tmp_path / "second")
    assert searches == [tmp_path / "first", tmp_path / "second"]


def test_a_simulation_is_never_cached(searches: list[Path], tmp_path: Path):
    model = load_model(DEPOSIT)
    spec = translate(model, **{**SETTINGS, "max_states": None})
    simulation = ModelTlcSettings(
        arguments=("-simulate", "num=5", "-depth", "10"), is_single_run=True, is_simulation=True
    )
    run_tlc(model, spec, is_strict_throws=False, workdir=tmp_path / "first", settings=simulation)
    run_tlc(model, spec, is_strict_throws=False, workdir=tmp_path / "second", settings=simulation)
    assert searches == [tmp_path / "first", tmp_path / "second"]


def test_output_tla_py_cannot_read_is_not_kept(searches: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    model = load_model(DEPOSIT)
    spec = translate(model, **SETTINGS)

    def no_verdict(_java: str, directory: Path, _settings: ModelTlcSettings) -> tuple[str, dict[str, float]]:
        searches.append(directory)
        return "TLC2 Version fake\nFinished in 01s\n", {}

    monkeypatch.setattr(tlc, "search", no_verdict)
    for attempt in ("first", "second"):
        with pytest.raises(TlcError):
            run_tlc(model, spec, is_strict_throws=False, workdir=tmp_path / attempt)
    assert searches == [tmp_path / "first", tmp_path / "second"]


def test_another_jar_is_another_key(searches: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    files = {"M.tla": "---- MODULE M ----\n===="}
    pinned = tlc_cache.key("java", files, ())
    other = tmp_path / "other.jar"
    shutil.copyfile(find_jar(), other)
    with other.open("ab") as jar:
        jar.write(b"\0")
    monkeypatch.setenv(JAR_ENVIRONMENT_VARIABLE, str(other))
    assert tlc_cache.key("java", files, ()) != pinned


NAMES_MODEL = """
NAMES = {"alpha", "beta", "gamma", "delta", "epsilon", "zeta", "eta", "theta", "iota", "kappa",
         "lambda", "mu", "nu", "xi", "omicron", "pi", "rho", "sigma", "tau", "upsilon"}
seen = 0


def look() -> None:
    global seen
    seen = len(NAMES)


def counts_every_name() -> bool:
    return seen in (0, 20)
"""
TRANSLATE = (
    "import sys; from pathlib import Path; from tla_py.model import load_model; from tla_py.translate import translate;"
    "print(translate(load_model(Path(sys.argv[1])), is_strict_throws=False, should_check_deadlock=False,"
    " max_states=100).module)"
)


def test_a_set_of_strings_translates_to_one_module_whatever_the_hash_seed(tmp_path: Path):
    model = tmp_path / "names.py"
    model.write_text(NAMES_MODEL)
    modules = {
        subprocess.run(
            [sys.executable, "-c", TRANSLATE, str(model)],
            env={**os.environ, "PYTHONHASHSEED": seed},
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        for seed in ("1", "2", "3")
    }
    assert len(modules) == 1
    assert '"alpha"' in modules.pop()

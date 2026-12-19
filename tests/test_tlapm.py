"""Proofs: tla-py tlapm runs the pinned official TLAPM, and prove() reads each obligation's status."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tla_py import ObligationStatus, prove, tlapm

SPECS = Path(__file__).parent / "specs"
TLA_PY = str(Path(sys.executable).parent / "tla-py")
# TLAPM is about 50 MB and its provers spawn several processes: its real runs are opt-in, and CI's tlapm job opts in.
needs_tlapm = pytest.mark.skipif(
    not os.environ.get("TLA_PY_TEST_TLAPM"), reason="set TLA_PY_TEST_TLAPM=1 to download and run the real TLAPM"
)

TOOLBOX_OUTPUT = """@!!BEGIN
@!!type:obligation
@!!id:1
@!!loc:20:3:20:5
@!!status:to be proved
@!!END

@!!BEGIN
@!!type:obligationsnumber
@!!count:2
@!!END

@!!BEGIN
@!!type:obligation
@!!id:1
@!!loc:20:3:20:5
@!!status:proved
@!!prover:ls4
@!!already:false
@!!END

@!!BEGIN
@!!type:obligation
@!!id:2
@!!loc:18:3:18:5
@!!status:failed
@!!prover:smt
@!!reason:timeout
@!!obl:
ASSUME NEW VARIABLE count
PROVE  count < 3

@!!END

@!!BEGIN
@!!type:obligation
@!!id:2
@!!loc:18:3:18:5
@!!status:failed
@!!prover:zenon
@!!reason:false
@!!END
"""


def test_toolbox_messages_read_into_obligations():
    proved, failed = tlapm._obligations(TOOLBOX_OUTPUT)
    assert (proved.id, proved.status, proved.prover) == (1, ObligationStatus.PROVED, "ls4")
    assert failed.status is ObligationStatus.FAILED
    assert failed.reason == "smt answered timeout, zenon answered false"
    assert failed.text == "ASSUME NEW VARIABLE count\nPROVE  count < 3"


def test_an_option_tla_ts_does_not_document_stops_the_run_with_1():
    run = subprocess.run([TLA_PY, "tlapm", "--erasefp", "f", "b", "M.tla"], capture_output=True, text=True, check=False)
    assert run.returncode == 1
    assert "tla-py tlapm does not support the tlapm option --erasefp" in run.stdout


def test_documented_options_keep_their_values():
    options, modules, unsupported = tlapm._split(["--threads", "1", "--toolbox", "3", "9", "-k", "A.tla", "B.tla"])
    assert (options, modules, unsupported) == (
        ["--threads", "1", "--toolbox", "3", "9", "-k"],
        ["A.tla", "B.tla"],
        None,
    )


def test_a_platform_without_a_release_fails_loud(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv(tlapm.TLAPM_ENVIRONMENT_VARIABLE, raising=False)
    monkeypatch.setattr(tlapm.sys, "platform", "win32")
    with pytest.raises(tlapm.TlapmError, match="publishes no release for win32"):
        tlapm.find_tlapm()


@needs_tlapm
def test_the_cli_proves_a_true_theorem_and_fails_a_false_one(tmp_path: Path):
    shutil.copytree(SPECS, tmp_path, dirs_exist_ok=True)
    proved = subprocess.run(
        [TLA_PY, "tlapm", "--threads", "1", "Proved.tla"], cwd=tmp_path, capture_output=True, text=True
    )
    assert proved.returncode == 0, proved.stdout + proved.stderr
    assert "All 6 obligations proved." in proved.stdout + proved.stderr
    unproved = subprocess.run(
        [TLA_PY, "tlapm", "--threads", "1", "Unproved.tla"], cwd=tmp_path, capture_output=True, text=True
    )
    assert unproved.returncode == 3
    assert "1/6 obligations failed." in unproved.stdout + unproved.stderr


@needs_tlapm
def test_prove_reports_each_obligation():
    proved = prove(SPECS / "Proved.tla")
    statuses = sorted(obligation.status for obligation in proved.obligations)
    assert statuses.count(ObligationStatus.PROVED) == 3
    assert statuses.count(ObligationStatus.TRIVIAL) == 3
    assert proved.missing_proof_count == proved.omitted_proof_count == 0
    unproved = prove((SPECS / "Unproved.tla").read_text())
    failed = [obligation for obligation in unproved.obligations if obligation.status is ObligationStatus.FAILED]
    assert len(failed) == 1
    assert failed[0].location.startswith("18:")
    assert "zenon answered" in (failed[0].reason or "")


@needs_tlapm
def test_prove_counts_missing_and_omitted_proofs():
    source = (
        "---- MODULE Gaps ----\nEXTENDS Naturals, TLAPS\nTHEOREM 1 + 1 = 2\nTHEOREM 2 + 2 = 4\n  PROOF OMITTED\n"
        "THEOREM 3 + 3 = 6\n  OBVIOUS\n====\n"
    )
    result = prove(source)
    assert (result.missing_proof_count, result.omitted_proof_count) == (1, 1)
    assert [obligation.status for obligation in result.obligations] == [ObligationStatus.PROVED]

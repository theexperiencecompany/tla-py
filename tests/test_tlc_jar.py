import hashlib
import socket
from pathlib import Path

import pytest

from tla_py import release_cache, tlc_jar


def test_download_refuses_a_file_whose_checksum_differs(tmp_path: Path):
    source = tmp_path / "tampered.jar"
    source.write_bytes(b"not the TLC release")
    destination = tmp_path / "cache" / "tla2tools.jar"
    with pytest.raises(release_cache.ReleaseError, match="refusing to use it"):
        release_cache.download(source.as_uri(), destination, expected_sha256=tlc_jar.TLC_SHA256)
    assert not destination.exists()
    assert list(destination.parent.iterdir()) == []


def test_download_keeps_a_file_whose_checksum_matches(tmp_path: Path):
    source = tmp_path / "release.jar"
    source.write_bytes(b"release bytes")
    destination = tmp_path / "cache" / "tla2tools.jar"
    release_cache.download(source.as_uri(), destination, expected_sha256=hashlib.sha256(b"release bytes").hexdigest())
    assert destination.read_bytes() == b"release bytes"


def test_find_jar_downloads_the_pinned_release_once_into_the_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    calls: list[str] = []
    monkeypatch.delenv(tlc_jar.JAR_ENVIRONMENT_VARIABLE, raising=False)
    monkeypatch.setenv(release_cache.CACHE_ENVIRONMENT_VARIABLE, str(tmp_path))
    monkeypatch.setattr(
        tlc_jar, "download", lambda url, destination, **_: calls.append(url) or destination.write_bytes(b"x")
    )
    first = tlc_jar.find_jar()
    second = tlc_jar.find_jar()
    assert first == second == tmp_path / f"tla2tools-{tlc_jar.TLC_VERSION}.jar"
    assert calls == [tlc_jar.TLC_URL]


def test_find_jar_fails_loud_when_the_override_is_missing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv(tlc_jar.JAR_ENVIRONMENT_VARIABLE, str(tmp_path / "absent.jar"))
    with pytest.raises(tlc_jar.TlcJarError, match="not a file"):
        tlc_jar.find_jar()


def test_the_pinned_release_is_a_copy_that_never_changes():
    """Regression: the TLA+ project rebuilt v1.8.0 in place, and no new machine could download it."""
    assert tlc_jar.TLC_URL.startswith("https://github.com/theexperiencecompany/tla-py/releases/download/")


def test_a_failed_download_is_an_error_tla_py_names(tmp_path: Path):
    with pytest.raises(release_cache.ReleaseError, match="couldn't download"):
        release_cache.download((tmp_path / "absent.jar").as_uri(), tmp_path / "x.jar", expected_sha256="")
    assert not (tmp_path / "x.jar").exists()


def test_a_server_that_never_answers_does_not_hang_the_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(release_cache, "STALLED_SECONDS", 0.2)
    with socket.create_server(("127.0.0.1", 0)) as server:
        url = f"http://127.0.0.1:{server.getsockname()[1]}/tla2tools.jar"
        with pytest.raises(release_cache.ReleaseError, match="couldn't download"):
            release_cache.download(url, tmp_path / "x.jar", expected_sha256="")
    assert list(tmp_path.iterdir()) == []

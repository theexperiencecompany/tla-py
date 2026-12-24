import hashlib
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
    assert first == second
    assert first.parent == tmp_path
    assert calls == [tlc_jar.TLC_URL]


def test_a_jar_cached_under_an_older_checksum_is_not_used(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """TLA+ replaced the v1.8.0 jar in place, so the version alone does not name one file."""
    monkeypatch.delenv(tlc_jar.JAR_ENVIRONMENT_VARIABLE, raising=False)
    monkeypatch.setenv(release_cache.CACHE_ENVIRONMENT_VARIABLE, str(tmp_path))
    monkeypatch.setattr(tlc_jar, "download", lambda _url, destination, **_: destination.write_bytes(b"x"))
    before = tlc_jar.find_jar()
    monkeypatch.setattr(tlc_jar, "TLC_SHA256", "0" * 64)
    assert tlc_jar.find_jar() != before


def test_find_jar_fails_loud_when_the_override_is_missing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv(tlc_jar.JAR_ENVIRONMENT_VARIABLE, str(tmp_path / "absent.jar"))
    with pytest.raises(tlc_jar.TlcJarError, match="not a file"):
        tlc_jar.find_jar()

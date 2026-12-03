"""Unit tests for the first-run binary downloader (issue #1).

All network access is mocked; the suite never touches the network.
"""

import io
import json
import sys
import time
import urllib.error
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

from pymordialdroid import binary_fetch
from pymordialdroid.binary_fetch import (
    BinaryDownloadError,
    ChecksumError,
    ManifestError,
    Package,
    UnsupportedPlatformError,
    _download_and_install,
    _latest_adb_package,
    ensure_binary,
    exe_name,
)


@pytest.fixture(autouse=True)
def _reset_manifest_memo():
    """Keep the in-process manifest memo from leaking between tests."""
    binary_fetch._LATEST_ADB_MEMO.clear()
    yield
    binary_fetch._LATEST_ADB_MEMO.clear()


@pytest.fixture()
def bin_dir(tmp_path, monkeypatch):
    """Point the downloader cache at a temp directory."""
    monkeypatch.setattr(binary_fetch, "BIN_DIR", tmp_path / "bin")
    monkeypatch.setattr(
        binary_fetch, "VERSIONS_FILE", tmp_path / "bin" / "versions.json"
    )
    return tmp_path / "bin"


def test_exe_name_matches_platform():
    expected = "adb.exe" if sys.platform == "win32" else "adb"
    assert exe_name("adb") == expected


def test_ensure_binary_skips_download_when_present(bin_dir):
    exe = binary_fetch.install_path("adb")
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.touch()
    with (
        patch.object(binary_fetch, "_is_current", return_value=True),
        patch.object(binary_fetch, "_download_and_install") as dl,
    ):
        assert ensure_binary("adb") == exe
        dl.assert_not_called()


def test_ensure_binary_unknown_name():
    with pytest.raises(ValueError):
        ensure_binary("not-a-binary")


def test_ensure_binary_unsupported_platform():
    with patch.object(
        binary_fetch, "platform_key", side_effect=UnsupportedPlatformError("nope")
    ):
        with pytest.raises(UnsupportedPlatformError):
            ensure_binary("adb")


def _write_garbage_download(url: str, dest: Path, desc: str) -> None:
    dest.write_bytes(b"not the real archive")


def test_checksum_mismatch_raises(bin_dir):
    pkg = Package(
        version="0.0-test",
        url="https://example.com/fake.zip",
        checksum="0" * 64,
        digest_type="sha256",
        kind="zip",
    )
    dest = binary_fetch.install_path("scrcpy")
    with patch.object(binary_fetch, "_download", side_effect=_write_garbage_download):
        with pytest.raises(ChecksumError) as excinfo:
            _download_and_install("scrcpy", pkg, dest)
    assert "SHA-256 mismatch" in str(excinfo.value)
    assert not dest.exists()


def test_offline_error_carries_manual_instructions(bin_dir):
    def boom(url: str, dest: Path, desc: str) -> None:
        raise urllib.error.URLError("no route to host")

    with patch.object(binary_fetch, "_download", side_effect=boom):
        with pytest.raises(BinaryDownloadError) as excinfo:
            ensure_binary("scrcpy")
    message = str(excinfo.value)
    assert "Manual install" in message
    assert "github.com/Genymobile" in message
    assert "~/.pymordialdroid/config.json" in message


# --- adb tracks the latest platform-tools release --------------------------

# Minimal excerpt of Google's repository manifest with the tags
# ``_latest_adb_package`` relies on (all child tags are unprefixed because
# the manifest binds every namespace to a prefix).
MANIFEST_XML = b"""<?xml version='1.0' encoding='utf-8'?>
<sdk:sdk-repository
    xmlns:sdk="http://schemas.android.com/sdk/android/repo/repository2/03"
    xmlns:common="http://schemas.android.com/repository/android/common/02">
  <remotePackage path="platform-tools">
    <revision><major>37</major><minor>0</minor><micro>3</micro></revision>
    <archives>
      <archive>
        <complete>
          <size>9571024</size>
          <checksum type="sha1">e1579b288a7ae4e9bc28dedec6a154d78b3c04ed</checksum>
          <url>platform-tools_r37.0.3-linux.zip</url>
        </complete>
        <host-os>linux</host-os>
      </archive>
      <archive>
        <complete>
          <size>16597626</size>
          <checksum type="sha1">d48920e2650321710b4d15d3acd9e277d59cd55b</checksum>
          <url>platform-tools_r37.0.3-darwin.zip</url>
        </complete>
        <host-os>macosx</host-os>
      </archive>
    </archives>
  </remotePackage>
</sdk:sdk-repository>
"""


class _FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_latest_adb_package_parses_manifest(monkeypatch):
    monkeypatch.setattr(binary_fetch, "_host_platform", lambda: "linux")
    monkeypatch.setattr(
        binary_fetch.urllib.request,
        "urlopen",
        lambda url, timeout: _FakeResponse(MANIFEST_XML),
    )
    pkg = _latest_adb_package()
    assert pkg.version == "37.0.3"
    assert (
        pkg.url == binary_fetch.ADB_DOWNLOAD_BASE + "platform-tools_r37.0.3-linux.zip"
    )
    assert pkg.checksum == "e1579b288a7ae4e9bc28dedec6a154d78b3c04ed"
    assert pkg.digest_type == "sha1"
    assert pkg.kind == "zip"


def test_latest_adb_package_selects_host_archive(monkeypatch):
    monkeypatch.setattr(binary_fetch, "_host_platform", lambda: "darwin")
    monkeypatch.setattr(
        binary_fetch.urllib.request,
        "urlopen",
        lambda url, timeout: _FakeResponse(MANIFEST_XML),
    )
    assert _latest_adb_package().url.endswith("platform-tools_r37.0.3-darwin.zip")


def test_latest_adb_package_manifest_unreachable(monkeypatch):
    def boom(url, timeout):
        raise urllib.error.URLError("no route to host")

    monkeypatch.setattr(binary_fetch.urllib.request, "urlopen", boom)
    with pytest.raises(ManifestError):
        _latest_adb_package()


def _fake_adb_zip_bytes() -> bytes:
    """A zip archive whose only files are fake ``adb`` executables.

    Both the POSIX and Windows names ship inside platform-tools archives,
    so the test works on every host.
    """
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("platform-tools/adb", "#!/bin/sh\nexit 0\n")
        zf.writestr("platform-tools/adb.exe", "#!fake\n")
    return buffer.getvalue()


def _adb_package(version: str = "37.0.3") -> Package:
    return Package(
        version=version,
        url="https://dl.google.com/android/repository/fake.zip",
        checksum="",  # filled per test
        digest_type="sha256",
        kind="zip",
    )


def test_ensure_binary_adb_downloads_latest(bin_dir, monkeypatch):
    import hashlib

    payload = _fake_adb_zip_bytes()
    pkg = _adb_package()
    pkg = Package(
        version=pkg.version,
        url=pkg.url,
        checksum=hashlib.sha256(payload).hexdigest(),
        digest_type="sha256",
        kind="zip",
    )
    monkeypatch.setattr(binary_fetch, "_latest_adb_package", lambda: pkg)
    monkeypatch.setattr(
        binary_fetch, "_download", lambda url, dest, desc: dest.write_bytes(payload)
    )
    exe = binary_fetch.install_path("adb")
    assert ensure_binary("adb") == exe
    recorded = json.loads((bin_dir / "versions.json").read_text())
    key = binary_fetch.platform_key()
    assert recorded[f"{key}:adb"] == "37.0.3"
    assert recorded[f"{key}:adb:checked_at"] > 0
    assert binary_fetch.is_binary_current("adb")


def test_ensure_binary_adb_keeps_cache_within_check_window(bin_dir, monkeypatch):
    exe = binary_fetch.install_path("adb")
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.touch()
    key = binary_fetch.platform_key()
    recorded = {
        f"{key}:adb": "37.0.3",
        f"{key}:adb:checked_at": time.time(),
    }
    bin_dir.joinpath("versions.json").write_text(json.dumps(recorded))
    with (
        patch.object(
            binary_fetch, "_latest_adb_package", side_effect=AssertionError("no fetch")
        ) as fetch,
        patch.object(binary_fetch, "_download_and_install") as dl,
    ):
        assert ensure_binary("adb") == exe
        fetch.assert_not_called()
        dl.assert_not_called()


def test_ensure_binary_adb_uses_cache_when_offline(bin_dir, monkeypatch):
    exe = binary_fetch.install_path("adb")
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.touch()
    key = binary_fetch.platform_key()
    recorded = {
        f"{key}:adb": "37.0.0",
        f"{key}:adb:checked_at": time.time()
        - binary_fetch.ADB_LATEST_CHECK_INTERVAL_S * 2,
    }
    bin_dir.joinpath("versions.json").write_text(json.dumps(recorded))
    with (
        patch.object(
            binary_fetch, "_latest_adb_package", side_effect=ManifestError("offline")
        ),
        patch.object(binary_fetch, "_download_and_install") as dl,
    ):
        assert ensure_binary("adb") == exe
        dl.assert_not_called()


def test_ensure_binary_adb_offline_without_cache_raises(bin_dir, monkeypatch):
    with (
        patch.object(
            binary_fetch, "_latest_adb_package", side_effect=ManifestError("offline")
        ),
        pytest.raises(BinaryDownloadError) as excinfo,
    ):
        ensure_binary("adb")
    message = str(excinfo.value)
    assert "Manual install" in message
    assert "developer.android.com/tools/releases/platform-tools" in message
    assert "repository2-3.xml" not in message


def test_ensure_binary_adb_updates_when_latest_changes(bin_dir, monkeypatch):
    """A cached older adb is replaced when the manifest has a newer one."""
    import hashlib

    payload = _fake_adb_zip_bytes()
    exe = binary_fetch.install_path("adb")
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_bytes(b"old binary")
    key = binary_fetch.platform_key()
    recorded = {
        f"{key}:adb": "37.0.0",
        f"{key}:adb:checked_at": time.time()
        - binary_fetch.ADB_LATEST_CHECK_INTERVAL_S * 2,
    }
    bin_dir.joinpath("versions.json").write_text(json.dumps(recorded))
    pkg = Package(
        version="37.0.3",
        url="https://dl.google.com/android/repository/fake.zip",
        checksum=hashlib.sha256(payload).hexdigest(),
        digest_type="sha256",
        kind="zip",
    )
    monkeypatch.setattr(binary_fetch, "_latest_adb_package", lambda: pkg)
    monkeypatch.setattr(
        binary_fetch, "_download", lambda url, dest, desc: dest.write_bytes(payload)
    )
    assert ensure_binary("adb") == exe
    recorded = json.loads((bin_dir / "versions.json").read_text())
    assert recorded[f"{binary_fetch.platform_key()}:adb"] == "37.0.3"


def test_adb_sha1_mismatch_raises(bin_dir):
    pkg = Package(
        version="37.0.3",
        url="https://dl.google.com/android/repository/fake.zip",
        checksum="0" * 40,
        digest_type="sha1",
        kind="zip",
    )
    dest = binary_fetch.install_path("adb")
    with patch.object(binary_fetch, "_download", side_effect=_write_garbage_download):
        with pytest.raises(ChecksumError) as excinfo:
            _download_and_install("adb", pkg, dest)
    assert "SHA-1 mismatch" in str(excinfo.value)
    assert not dest.exists()


def test_config_override_skips_download(tmp_path):
    """Explicit paths never trigger the downloader."""
    from pymordialdroid.config import resolve_system_config

    fake_adb = tmp_path / "adb"
    fake_scrcpy = tmp_path / "scrcpy"
    fake_adb.touch()
    fake_scrcpy.touch()
    with patch.object(
        binary_fetch, "ensure_binary", side_effect=AssertionError("must not download")
    ):
        cfg = resolve_system_config(adb_override=fake_adb, scrcpy_override=fake_scrcpy)
    assert cfg.adb_bin_path == fake_adb
    assert cfg.scrcpy_bin_path == fake_scrcpy


def test_config_two_call_sequence_downloads_stale_adb(bin_dir, monkeypatch):
    """Regression: the real config.py sequence is is_binary_current() then
    ensure_binary(). A pending update must survive that two-call sequence —
    no timestamp may be stamped that hides it from the second call."""
    import hashlib

    payload = _fake_adb_zip_bytes()
    pkg = Package(
        version="37.0.3",
        url="https://dl.google.com/android/repository/fake.zip",
        checksum=hashlib.sha256(payload).hexdigest(),
        digest_type="sha256",
        kind="zip",
    )
    exe = binary_fetch.install_path("adb")
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_bytes(b"old binary")
    key = binary_fetch.platform_key()
    recorded = {
        f"{key}:adb": "37.0.0",
        f"{key}:adb:checked_at": time.time()
        - binary_fetch.ADB_LATEST_CHECK_INTERVAL_S * 2,
    }
    bin_dir.joinpath("versions.json").write_text(json.dumps(recorded))
    monkeypatch.setattr(binary_fetch, "_latest_adb_package", lambda: pkg)
    with patch.object(
        binary_fetch,
        "_download",
        side_effect=lambda url, dest, desc: dest.write_bytes(payload),
    ) as dl:
        assert binary_fetch.is_binary_current("adb") is False
        assert ensure_binary("adb") == exe
        dl.assert_called_once()
    assert b"old binary" not in exe.read_bytes()
    recorded = json.loads((bin_dir / "versions.json").read_text())
    assert recorded[f"{key}:adb"] == "37.0.3"


def test_adb_update_pending_does_not_stamp_checked_at(bin_dir, monkeypatch):
    key = binary_fetch.platform_key()
    exe = binary_fetch.install_path("adb")
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.touch()
    old_checked = time.time() - binary_fetch.ADB_LATEST_CHECK_INTERVAL_S * 2
    bin_dir.joinpath("versions.json").write_text(
        json.dumps({f"{key}:adb": "37.0.0", f"{key}:adb:checked_at": old_checked})
    )
    pkg = Package(
        version="37.0.3",
        url="https://dl.google.com/android/repository/fake.zip",
        checksum="0" * 40,
        digest_type="sha1",
        kind="zip",
    )
    monkeypatch.setattr(binary_fetch, "_latest_adb_package", lambda: pkg)
    assert binary_fetch.is_binary_current("adb") is False
    recorded = json.loads((bin_dir / "versions.json").read_text())
    assert recorded[f"{key}:adb:checked_at"] == old_checked
    assert "manifest_failed_at" not in json.dumps(recorded)


def test_adb_stamps_checked_at_when_cache_confirmed(bin_dir, monkeypatch):
    key = binary_fetch.platform_key()
    exe = binary_fetch.install_path("adb")
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.touch()
    old_checked = time.time() - binary_fetch.ADB_LATEST_CHECK_INTERVAL_S * 2
    bin_dir.joinpath("versions.json").write_text(
        json.dumps({f"{key}:adb": "37.0.3", f"{key}:adb:checked_at": old_checked})
    )
    pkg = Package(
        version="37.0.3",
        url="https://dl.google.com/android/repository/fake.zip",
        checksum="e" * 40,
        digest_type="sha1",
        kind="zip",
    )
    monkeypatch.setattr(binary_fetch, "_latest_adb_package", lambda: pkg)
    assert binary_fetch.is_binary_current("adb") is True
    recorded = json.loads((bin_dir / "versions.json").read_text())
    assert recorded[f"{key}:adb:checked_at"] > old_checked


def test_adb_failure_stamp_prevents_retry_loop(bin_dir, monkeypatch):
    """An unreachable manifest stamps manifest_failed_at so subsequent
    calls inside the window do not re-fetch."""
    key = binary_fetch.platform_key()
    exe = binary_fetch.install_path("adb")
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.touch()
    old_checked = time.time() - binary_fetch.ADB_LATEST_CHECK_INTERVAL_S * 2
    bin_dir.joinpath("versions.json").write_text(
        json.dumps({f"{key}:adb": "37.0.0", f"{key}:adb:checked_at": old_checked})
    )
    with patch.object(
        binary_fetch, "_latest_adb_package", side_effect=ManifestError("offline")
    ) as fetch:
        assert binary_fetch.is_binary_current("adb") is True
        recorded = json.loads((bin_dir / "versions.json").read_text())
        assert recorded[f"{key}:adb:manifest_failed_at"] > 0
        assert binary_fetch.is_binary_current("adb") is True
        fetch.assert_called_once()


def test_latest_adb_package_selects_windows_archive(monkeypatch):
    monkeypatch.setattr(binary_fetch, "_host_platform", lambda: "win32")
    monkeypatch.setattr(
        binary_fetch.urllib.request,
        "urlopen",
        lambda url, timeout: _FakeResponse(
            MANIFEST_XML.replace(b"macosx", b"windows").replace(
                b"platform-tools_r37.0.3-darwin.zip", b"platform-tools_r37.0.3-win.zip"
            )
        ),
    )
    assert _latest_adb_package().url.endswith("platform-tools_r37.0.3-win.zip")


def test_latest_adb_package_skips_obsolete_entry(monkeypatch):
    obsolete_first = MANIFEST_XML.replace(
        b'<remotePackage path="platform-tools">',
        b'<remotePackage path="platform-tools"><obsolete></obsolete>'
        b"<revision><major>1</major></revision>"
        b'<archives><archive><complete><checksum type="sha1">aa</checksum>'
        b"<url>old.zip</url></complete><host-os>linux</host-os></archive></archives>"
        b"</remotePackage>"
        b'<remotePackage path="platform-tools">',
        1,
    )
    monkeypatch.setattr(binary_fetch, "_host_platform", lambda: "linux")
    monkeypatch.setattr(
        binary_fetch.urllib.request,
        "urlopen",
        lambda url, timeout: _FakeResponse(obsolete_first),
    )
    assert _latest_adb_package().url.endswith("platform-tools_r37.0.3-linux.zip")


def test_latest_adb_package_rejects_absolute_url(monkeypatch):
    hostile = MANIFEST_XML.replace(
        b"<url>platform-tools_r37.0.3-linux.zip</url>",
        b"<url>https://evil.example.com/adb.zip</url>",
    )
    monkeypatch.setattr(binary_fetch, "_host_platform", lambda: "linux")
    monkeypatch.setattr(
        binary_fetch.urllib.request,
        "urlopen",
        lambda url, timeout: _FakeResponse(hostile),
    )
    with pytest.raises(ManifestError):
        _latest_adb_package()


def test_latest_adb_package_rejects_non_sha1_checksum(monkeypatch):
    alien = MANIFEST_XML.replace(b'type="sha1"', b'type="md5"')
    monkeypatch.setattr(binary_fetch, "_host_platform", lambda: "linux")
    monkeypatch.setattr(
        binary_fetch.urllib.request,
        "urlopen",
        lambda url, timeout: _FakeResponse(alien),
    )
    with pytest.raises(ManifestError):
        _latest_adb_package()


def test_latest_adb_package_unparseable_manifest(monkeypatch):
    monkeypatch.setattr(
        binary_fetch.urllib.request,
        "urlopen",
        lambda url, timeout: _FakeResponse(b"<not-xml"),
    )
    with pytest.raises(ManifestError):
        _latest_adb_package()


def test_latest_adb_package_no_matching_host_os(monkeypatch):
    monkeypatch.setattr(binary_fetch, "_host_platform", lambda: "linux")
    monkeypatch.setattr(
        binary_fetch.urllib.request,
        "urlopen",
        lambda url, timeout: _FakeResponse(
            MANIFEST_XML.replace(
                b"<host-os>linux</host-os>", b"<host-os>sunos</host-os>"
            )
        ),
    )
    with pytest.raises(ManifestError):
        _latest_adb_package()


def test_download_size_mismatch_raises(bin_dir):
    payload = _fake_adb_zip_bytes()
    pkg = Package(
        version="37.0.3",
        url="https://dl.google.com/android/repository/fake.zip",
        checksum="0" * 64,
        digest_type="sha256",
        kind="zip",
        size=len(payload) + 1,
    )
    dest = binary_fetch.install_path("adb")
    with patch.object(
        binary_fetch, "_download", lambda url, dest, desc: dest.write_bytes(payload)
    ):
        with pytest.raises(ChecksumError) as excinfo:
            _download_and_install("adb", pkg, dest)
    assert "Size mismatch" in str(excinfo.value)
    assert not dest.exists()


def test_download_copies_sibling_dlls(bin_dir):
    """Windows archives ship runtime DLLs next to adb.exe; without them the
    copied exe cannot load."""
    import hashlib

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("platform-tools/adb", b"fake exe")
        zf.writestr("platform-tools/adb.exe", b"fake exe")
        zf.writestr("platform-tools/AdbWinApi.dll", b"fake dll")
        zf.writestr("platform-tools/AdbWinUsbApi.dll", b"fake dll 2")
    payload = buffer.getvalue()
    pkg = Package(
        version="37.0.3",
        url="https://dl.google.com/android/repository/fake.zip",
        checksum=hashlib.sha256(payload).hexdigest(),
        digest_type="sha256",
        kind="zip",
    )
    dest = binary_fetch.install_path("adb")
    with patch.object(
        binary_fetch, "_download", lambda url, dest, desc: dest.write_bytes(payload)
    ):
        _download_and_install("adb", pkg, dest)
    assert (dest.parent / "AdbWinApi.dll").exists()
    assert (dest.parent / "AdbWinUsbApi.dll").exists()


def test_recorded_versions_non_dict_is_ignored(bin_dir):
    exe = binary_fetch.install_path("adb")
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.touch()
    bin_dir.joinpath("versions.json").write_text(json.dumps(["not", "a", "dict"]))
    with patch.object(
        binary_fetch, "_latest_adb_package", side_effect=AssertionError("no fetch")
    ):
        # No recorded version -> not current -> would fetch; the point is
        # that the corrupt file does not crash the predicate.
        assert binary_fetch.is_binary_current("adb") is False


def test_latest_adb_package_reads_manifest_size(monkeypatch):
    monkeypatch.setattr(binary_fetch, "_host_platform", lambda: "linux")
    monkeypatch.setattr(
        binary_fetch.urllib.request,
        "urlopen",
        lambda url, timeout: _FakeResponse(MANIFEST_XML),
    )
    assert _latest_adb_package().size == 9571024


def test_memo_hits_within_window_and_expires(bin_dir, monkeypatch):
    """The per-process manifest memo serves one fetch per sequence and
    re-resolves once the memo ages past the check interval."""
    calls = []

    def counting_urlopen(url, timeout):
        calls.append(url)
        return _FakeResponse(MANIFEST_XML)

    monkeypatch.setattr(binary_fetch, "_host_platform", lambda: "linux")
    monkeypatch.setattr(binary_fetch.urllib.request, "urlopen", counting_urlopen)
    first = _latest_adb_package()
    second = _latest_adb_package()
    assert first == second
    assert len(calls) == 1  # memo hit, no second fetch

    resolved_at, pkg = binary_fetch._LATEST_ADB_MEMO["pkg"]
    binary_fetch._LATEST_ADB_MEMO["pkg"] = (
        resolved_at - binary_fetch.ADB_LATEST_CHECK_INTERVAL_S,
        pkg,
    )
    _latest_adb_package()
    assert len(calls) == 2  # expired memo re-resolves


def test_install_dirs_are_isolated(bin_dir):
    """adb's and scrcpy's runtime DLLs live in separate directories, so one
    install cannot overwrite the other's DLLs."""
    import hashlib

    adb_buffer = io.BytesIO()
    with zipfile.ZipFile(adb_buffer, "w") as zf:
        zf.writestr("platform-tools/adb", b"adb exe")
        zf.writestr("platform-tools/adb.exe", b"adb exe")
        zf.writestr("platform-tools/AdbWinApi.dll", b"adb runtime")
    adb_payload = adb_buffer.getvalue()
    adb_pkg = Package(
        version="37.0.3",
        url="https://dl.google.com/android/repository/fake.zip",
        checksum=hashlib.sha256(adb_payload).hexdigest(),
        digest_type="sha256",
        kind="zip",
    )
    with patch.object(
        binary_fetch,
        "_download",
        side_effect=lambda u, d, desc: d.write_bytes(adb_payload),
    ):
        _download_and_install("adb", adb_pkg, binary_fetch.install_path("adb"))

    scrcpy_buffer = io.BytesIO()
    with zipfile.ZipFile(scrcpy_buffer, "w") as zf:
        zf.writestr("scrcpy/scrcpy", b"scrcpy exe")
        zf.writestr("scrcpy/scrcpy.exe", b"scrcpy exe")
        zf.writestr("scrcpy/AdbWinApi.dll", b"scrcpy runtime")
    scrcpy_payload = scrcpy_buffer.getvalue()
    scrcpy_pkg = Package(
        version="4.1",
        url="https://github.com/Genymobile/scrcpy/releases/download/v4.1/fake.zip",
        checksum=hashlib.sha256(scrcpy_payload).hexdigest(),
        digest_type="sha256",
        kind="zip",
    )
    with patch.object(
        binary_fetch,
        "_download",
        side_effect=lambda u, d, desc: d.write_bytes(scrcpy_payload),
    ):
        _download_and_install("scrcpy", scrcpy_pkg, binary_fetch.install_path("scrcpy"))

    adb_dll = binary_fetch.install_path("adb").parent / "AdbWinApi.dll"
    scrcpy_dll = binary_fetch.install_path("scrcpy").parent / "AdbWinApi.dll"
    assert adb_dll.read_bytes() == b"adb runtime"
    assert scrcpy_dll.read_bytes() == b"scrcpy runtime"


def test_scrcpy_server_blob_installed_next_to_binary(bin_dir):
    import hashlib

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("scrcpy/scrcpy", b"scrcpy exe")
        zf.writestr("scrcpy/scrcpy.exe", b"scrcpy exe")
        zf.writestr("scrcpy/scrcpy-server", b"fake server blob")
    payload = buffer.getvalue()
    pkg = Package(
        version="4.1",
        url="https://github.com/Genymobile/scrcpy/releases/download/v4.1/fake.zip",
        checksum=hashlib.sha256(payload).hexdigest(),
        digest_type="sha256",
        kind="zip",
    )
    with patch.object(
        binary_fetch, "_download", side_effect=lambda u, d, desc: d.write_bytes(payload)
    ):
        _download_and_install("scrcpy", pkg, binary_fetch.install_path("scrcpy"))
    blob = binary_fetch.install_path("scrcpy").parent / "scrcpy-server"
    assert blob.is_file()
    assert blob.read_bytes() == b"fake server blob"


def test_offline_fallback_stamps_and_warns(bin_dir, caplog):
    """Cached-but-unrecorded adb + unreachable manifest: keep the binary,
    stamp the failure so later launches do not retry, and warn loudly."""
    import logging

    dest = binary_fetch.install_path("adb")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.touch()
    with (
        patch.object(
            binary_fetch,
            "_latest_adb_package",
            side_effect=ManifestError(
                f"Cannot fetch {binary_fetch.ADB_MANIFEST_URL}: offline"
            ),
        ),
        caplog.at_level(logging.WARNING, logger="pymordialdroid"),
        patch.object(binary_fetch, "_download_and_install") as dl,
    ):
        assert ensure_binary("adb") == dest
        dl.assert_not_called()
    key = binary_fetch.platform_key()
    recorded = json.loads((bin_dir / "versions.json").read_text())
    assert recorded[f"{key}:adb:manifest_failed_at"] > 0
    assert "keeping cached binary" in caplog.text


def test_manual_instructions_download_line(bin_dir):
    """The offline-no-cache message's actionable line points at the
    platform-tools page, even though the cause quotes the manifest URL."""
    with (
        patch.object(
            binary_fetch,
            "_latest_adb_package",
            side_effect=ManifestError(
                f"Cannot fetch {binary_fetch.ADB_MANIFEST_URL}: offline"
            ),
        ),
        pytest.raises(BinaryDownloadError) as excinfo,
    ):
        ensure_binary("adb")
    message = str(excinfo.value)
    assert f"Download: {binary_fetch.ADB_MANUAL_URL}" in message
    # The cause may quote the manifest; the instruction line must not.
    download_line = next(
        line for line in message.splitlines() if line.strip().startswith("1. Download")
    )
    assert binary_fetch.ADB_MANUAL_URL in download_line
    assert binary_fetch.ADB_MANIFEST_URL not in download_line


def test_legacy_posix_layout_migrates_without_download(bin_dir, monkeypatch):
    """#27 left bin/adb as a regular file; the upgrade must move it into
    bin/adb/adb and keep serving it — no crash, no re-download."""
    key = binary_fetch.platform_key()
    legacy = bin_dir / exe_name("adb")
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_bytes(b"migrated exe")
    recorded = {
        f"{key}:adb": "37.0.3",
        f"{key}:adb:checked_at": time.time(),
    }
    bin_dir.joinpath("versions.json").write_text(json.dumps(recorded))
    with patch.object(
        binary_fetch, "_latest_adb_package", side_effect=AssertionError("no download")
    ):
        dest = ensure_binary("adb")
    assert dest == binary_fetch.install_path("adb")
    assert legacy.is_dir()  # the file became the directory
    assert not legacy.is_file()
    assert dest.read_bytes() == b"migrated exe"
    assert not (bin_dir / ".adb.legacy").exists()


def test_legacy_windows_layout_moves_runtime_dlls(bin_dir):
    legacy_exe = bin_dir / exe_name("adb")  # adb.exe on Windows
    legacy_exe.parent.mkdir(parents=True, exist_ok=True)
    legacy_exe.write_bytes(b"legacy adb.exe")
    (bin_dir / "AdbWinApi.dll").write_bytes(b"adb runtime")
    (bin_dir / "AdbWinUsbApi.dll").write_bytes(b"adb runtime 2")
    dest = binary_fetch.install_path("adb")
    binary_fetch._migrate_legacy_layout("adb", dest)
    assert dest.read_bytes() == b"legacy adb.exe"
    assert (dest.parent / "AdbWinApi.dll").read_bytes() == b"adb runtime"
    assert (dest.parent / "AdbWinUsbApi.dll").read_bytes() == b"adb runtime 2"
    assert not (bin_dir / "AdbWinApi.dll").exists()


def test_legacy_scrcpy_layout_moves_dlls_and_server_blob(bin_dir):
    legacy_exe = bin_dir / exe_name("scrcpy")
    legacy_exe.parent.mkdir(parents=True, exist_ok=True)
    legacy_exe.write_bytes(b"legacy scrcpy")
    (bin_dir / "SDL3.dll").write_bytes(b"sdl")
    (bin_dir / "scrcpy-server").write_bytes(b"server blob")
    dest = binary_fetch.install_path("scrcpy")
    binary_fetch._migrate_legacy_layout("scrcpy", dest)
    assert dest.read_bytes() == b"legacy scrcpy"
    assert (dest.parent / "SDL3.dll").read_bytes() == b"sdl"
    assert (dest.parent / "scrcpy-server").read_bytes() == b"server blob"
    assert not (bin_dir / "scrcpy-server").exists()


def test_offline_failure_stamp_suppresses_retry(bin_dir):
    """After a manifest failure, a second ensure_binary on the cached
    (unrecorded) binary must not touch the network again."""
    dest = binary_fetch.install_path("adb")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.touch()
    with (
        patch.object(
            binary_fetch,
            "_latest_adb_package",
            side_effect=ManifestError("Cannot fetch manifest: offline"),
        ) as fetch,
        patch.object(binary_fetch, "_download_and_install") as dl,
    ):
        assert ensure_binary("adb") == dest
        assert ensure_binary("adb") == dest
        assert dl.assert_not_called() is None
        fetch.assert_called_once()


def test_mkdir_failure_raises_binary_download_error(bin_dir):
    """Install-dir creation failures surface as BinaryDownloadError (the
    contract config.py catches), not a raw OSError."""
    import hashlib
    import pathlib

    payload = _fake_adb_zip_bytes()
    pkg = Package(
        version="37.0.3",
        url="https://dl.google.com/android/repository/fake.zip",
        checksum=hashlib.sha256(payload).hexdigest(),
        digest_type="sha256",
        kind="zip",
    )
    dest = binary_fetch.install_path("adb")
    with (
        patch.object(
            pathlib.Path,
            "mkdir",
            side_effect=PermissionError(13, "permission denied"),
        ),
        patch.object(
            binary_fetch,
            "_download",
            side_effect=lambda u, d, desc: d.write_bytes(payload),
        ),
        pytest.raises(BinaryDownloadError),
    ):
        _download_and_install("adb", pkg, dest)


def test_stamp_survives_readonly_versions_file(bin_dir, caplog):
    """A read-only versions.json must not turn the offline bookkeeping
    write into a startup failure."""
    import logging

    dest = binary_fetch.install_path("adb")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.touch()
    versions = bin_dir.joinpath("versions.json")
    versions.write_text("{}")
    versions.chmod(0o444)
    try:
        with (
            patch.object(
                binary_fetch,
                "_latest_adb_package",
                side_effect=ManifestError("Cannot fetch manifest: offline"),
            ),
            caplog.at_level(logging.WARNING, logger="pymordialdroid"),
        ):
            assert ensure_binary("adb") == dest  # fail-open, no OSError
        assert "Could not update" in caplog.text
    finally:
        versions.chmod(0o644)


def test_scrcpy_migration_leaves_adb_dlls_when_legacy_adb_present(bin_dir):
    """Reverse migration order: scrcpy first must not steal the adb runtime
    DLLs away from a still-unmigrated legacy adb.exe (happens when adb_path
    is overridden); a later adb migration still finds them."""
    legacy_adb = bin_dir / exe_name("adb")  # bin/adb.exe on Windows, bin/adb on POSIX
    legacy_adb.parent.mkdir(parents=True, exist_ok=True)
    legacy_adb.write_bytes(b"legacy adb exe")
    (bin_dir / "AdbWinApi.dll").write_bytes(b"adb runtime")
    (bin_dir / "AdbWinUsbApi.dll").write_bytes(b"adb runtime 2")
    (bin_dir / exe_name("scrcpy")).write_bytes(b"legacy scrcpy")
    (bin_dir / "SDL3.dll").write_bytes(b"sdl")
    (bin_dir / "scrcpy-server").write_bytes(b"server blob")

    binary_fetch._migrate_legacy_layout("scrcpy", binary_fetch.install_path("scrcpy"))
    # scrcpy took its own runtime + blob, but not adb's DLLs
    assert (bin_dir / "AdbWinApi.dll").read_bytes() == b"adb runtime"
    assert (bin_dir / "AdbWinUsbApi.dll").read_bytes() == b"adb runtime 2"
    scrcpy_dir = binary_fetch.install_path("scrcpy").parent
    assert (scrcpy_dir / "SDL3.dll").read_bytes() == b"sdl"
    assert (scrcpy_dir / "scrcpy-server").read_bytes() == b"server blob"

    binary_fetch._migrate_legacy_layout("adb", binary_fetch.install_path("adb"))
    adb_dir = binary_fetch.install_path("adb").parent
    assert binary_fetch.install_path("adb").read_bytes() == b"legacy adb exe"
    assert (adb_dir / "AdbWinApi.dll").read_bytes() == b"adb runtime"
    assert (adb_dir / "AdbWinUsbApi.dll").read_bytes() == b"adb runtime 2"
    assert not (bin_dir / "AdbWinApi.dll").exists()


def test_migration_failure_raises_contract_and_restores(bin_dir):
    """A mid-migration OSError surfaces as BinaryDownloadError with the
    binary-specific download page, and the legacy install is restored."""
    import pathlib

    legacy = bin_dir / exe_name("scrcpy")
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_bytes(b"legacy scrcpy")

    real_replace = pathlib.Path.replace
    dest = binary_fetch.install_path("scrcpy")
    staging = bin_dir / ".scrcpy.legacy"
    failed_once = False

    def failing_replace(self, target):
        # Fail exactly the first staging→dest move (the migration step);
        # let later calls — including the restore fallback to dest — through.
        nonlocal failed_once
        if self == staging and target == dest and not failed_once:
            failed_once = True
            raise PermissionError(13, "nope")
        return real_replace(self, target)

    with patch.object(pathlib.Path, "replace", failing_replace):
        with pytest.raises(BinaryDownloadError) as excinfo:
            binary_fetch._migrate_legacy_layout("scrcpy", dest)
    message = str(excinfo.value)
    assert f"Download: {binary_fetch.SCRCPY_MANUAL_URL}" in message
    assert binary_fetch.ADB_MANUAL_URL not in message
    # Partial migration is undone: the exe is back (on POSIX the original
    # path became the install directory, so it lands at its new home), and
    # no staging leftovers remain.
    assert dest.is_file() and dest.read_bytes() == b"legacy scrcpy"
    assert not (bin_dir / ".scrcpy.legacy").exists()


def test_record_survives_readonly_versions_file(bin_dir, caplog):
    """A successful install on a read-only versions.json completes and
    warns instead of raising bare OSError past config's contract."""
    import hashlib
    import logging

    payload = _fake_adb_zip_bytes()
    pkg = Package(
        version="37.0.3",
        url="https://dl.google.com/android/repository/fake.zip",
        checksum=hashlib.sha256(payload).hexdigest(),
        digest_type="sha256",
        kind="zip",
    )
    versions = bin_dir.joinpath("versions.json")
    bin_dir.mkdir(parents=True, exist_ok=True)
    versions.write_text("{}")
    versions.chmod(0o444)
    try:
        with (
            patch.object(
                binary_fetch,
                "_download",
                side_effect=lambda u, d, desc: d.write_bytes(payload),
            ),
            caplog.at_level(logging.WARNING, logger="pymordialdroid"),
        ):
            dest = binary_fetch.install_path("adb")
            _download_and_install("adb", pkg, dest)
        assert dest.is_file()
        assert "Could not update" in caplog.text
    finally:
        versions.chmod(0o644)


def test_directory_at_dest_is_not_served(bin_dir):
    """A directory squatting at the install path is not a usable binary;
    the cache checks must not return it."""
    dest = binary_fetch.install_path("adb")
    dest.mkdir(parents=True, exist_ok=True)
    with (
        patch.object(
            binary_fetch,
            "_latest_adb_package",
            side_effect=ManifestError("Cannot fetch manifest: offline"),
        ),
        pytest.raises(BinaryDownloadError),
    ):
        ensure_binary("adb")


def test_failed_sibling_move_undoes_partial_migration(bin_dir):
    """A sibling-move failure after the exe landed must roll back every
    completed move — siblings to bin/ root, exe out of its new home — so
    no half-migrated install (e.g. adb.exe without its DLLs) survives."""
    import pathlib

    legacy = bin_dir / exe_name("scrcpy")
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_bytes(b"legacy scrcpy")
    # Two siblings, alphabetically ordered so the failing one ("zzz.dll")
    # is attempted only after "SDL3.dll" has already been committed — the
    # rollback must undo that committed move.
    (bin_dir / "SDL3.dll").write_bytes(b"sdl")
    (bin_dir / "zzz.dll").write_bytes(b"zzz")

    real_replace = pathlib.Path.replace
    sdl_target = binary_fetch.install_path("scrcpy").parent / "SDL3.dll"
    zzz_target = binary_fetch.install_path("scrcpy").parent / "zzz.dll"

    def failing_replace(self, target):
        if target == zzz_target:
            raise PermissionError(13, "nope")  # SDL3 already committed by now
        return real_replace(self, target)

    with patch.object(pathlib.Path, "replace", failing_replace):
        with pytest.raises(BinaryDownloadError):
            binary_fetch._migrate_legacy_layout(
                "scrcpy", binary_fetch.install_path("scrcpy")
            )
    # Everything rolled back: no staging leftover, both DLLs back at root,
    # and the exe is somewhere intact (old path, or its new home on POSIX
    # where the old path became the install directory).
    assert (bin_dir / "SDL3.dll").is_file()
    assert (bin_dir / "zzz.dll").is_file()
    assert not sdl_target.exists()
    assert not zzz_target.exists()
    assert not (bin_dir / ".scrcpy.legacy").exists()
    exe = binary_fetch.install_path("scrcpy")
    assert legacy.is_file() or exe.is_file()
    if exe.is_file():
        assert exe.read_bytes() == b"legacy scrcpy"


def test_stranded_staging_file_is_recovered(bin_dir):
    """A bin/.<name>.legacy staging file left by an earlier failed run is
    adopted on the next call instead of being ignored forever."""
    key = binary_fetch.platform_key()
    staging = bin_dir / ".adb.legacy"
    staging.parent.mkdir(parents=True, exist_ok=True)
    staging.write_bytes(b"stranded exe")
    bin_dir.joinpath("versions.json").write_text(
        json.dumps({f"{key}:adb": "37.0.3", f"{key}:adb:checked_at": time.time()})
    )
    with patch.object(
        binary_fetch, "_latest_adb_package", side_effect=AssertionError("no fetch")
    ):
        dest = ensure_binary("adb")
    assert dest == binary_fetch.install_path("adb")
    assert dest.read_bytes() == b"stranded exe"
    assert not staging.exists()


def test_sidecar_record_prevents_reinstall_on_readonly_versions(bin_dir):
    """With an unwritable versions.json, the .installed sidecar keeps the
    recorded version, so the next run serves the cache instead of
    re-downloading."""
    import hashlib

    payload = _fake_adb_zip_bytes()
    pkg = Package(
        version="37.0.3",
        url="https://dl.google.com/android/repository/fake.zip",
        checksum=hashlib.sha256(payload).hexdigest(),
        digest_type="sha256",
        kind="zip",
    )
    versions = bin_dir.joinpath("versions.json")
    bin_dir.mkdir(parents=True, exist_ok=True)
    versions.write_text("{}")
    versions.chmod(0o444)
    try:
        with (
            patch.object(binary_fetch, "_latest_adb_package", lambda: pkg),
            patch.object(
                binary_fetch,
                "_download",
                side_effect=lambda u, d, desc: d.write_bytes(payload),
            ) as dl,
        ):
            dest = ensure_binary("adb")
            assert dest.is_file()
            assert dl.call_count == 1
            # Next run: sidecar version matches, no download, no fetch.
            with patch.object(
                binary_fetch, "_download", side_effect=AssertionError("no download")
            ) as dl2:
                assert ensure_binary("adb") == dest
                dl2.assert_not_called()
    finally:
        versions.chmod(0o644)
    sidecar = binary_fetch._sidecar_path("adb")
    assert sidecar.is_file()
    assert json.loads(sidecar.read_text())["version"] == "37.0.3"


def test_scrcpy_adopts_dlls_without_legacy_adb(bin_dir):
    """The guard's positive branch: with no legacy adb exe around, scrcpy's
    migration takes the AdbWin DLLs too, leaving bin/ root clean."""
    legacy = bin_dir / exe_name("scrcpy")
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_bytes(b"legacy scrcpy")
    (bin_dir / "AdbWinApi.dll").write_bytes(b"adb runtime")
    (bin_dir / "AdbWinUsbApi.dll").write_bytes(b"adb runtime 2")
    (bin_dir / "SDL3.dll").write_bytes(b"sdl")
    (bin_dir / "scrcpy-server").write_bytes(b"server blob")

    binary_fetch._migrate_legacy_layout("scrcpy", binary_fetch.install_path("scrcpy"))
    scrcpy_dir = binary_fetch.install_path("scrcpy").parent
    for stray in ("AdbWinApi.dll", "AdbWinUsbApi.dll", "SDL3.dll", "scrcpy-server"):
        assert (scrcpy_dir / stray).is_file()
        assert not (bin_dir / stray).exists()


def test_post_rollback_call_finishes_sibling_migration(bin_dir):
    """After a POSIX-collision rollback the exe sits at its new home and
    bin/<name> is a directory; the next call must still migrate the
    siblings the rollback returned to bin/ root."""
    exe_dir = binary_fetch.install_path("scrcpy")
    exe_dir.parent.mkdir(parents=True, exist_ok=True)
    exe_dir.write_bytes(b"scrcpy exe")
    (bin_dir / "scrcpy-server").write_bytes(b"server blob")
    key = binary_fetch.platform_key()
    bin_dir.joinpath("versions.json").write_text(
        json.dumps({f"{key}:scrcpy": binary_fetch.SCRCPY_VERSION})
    )
    assert ensure_binary("scrcpy") == exe_dir
    assert (exe_dir.parent / "scrcpy-server").read_bytes() == b"server blob"
    assert not (bin_dir / "scrcpy-server").exists()


def test_sidecar_newer_version_wins_over_stale_versions_record(bin_dir):
    """versions.json became unwritable after holding an older record: the
    newer sidecar install must win, not trigger a redundant re-download
    of the already-installed version every freshness window."""
    import hashlib

    payload = _fake_adb_zip_bytes()
    pkg = Package(
        version="37.0.3",
        url="https://dl.google.com/android/repository/fake.zip",
        checksum=hashlib.sha256(payload).hexdigest(),
        digest_type="sha256",
        kind="zip",
    )
    key = binary_fetch.platform_key()
    dest = binary_fetch.install_path("adb")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(b"installed 37.0.3 exe")
    # Both timestamps are outside the freshness window (so the manifest is
    # consulted and the version comparison decides), but the sidecar is
    # the newer record.
    stale_at = time.time() - binary_fetch.ADB_LATEST_CHECK_INTERVAL_S * 3
    less_stale_at = time.time() - binary_fetch.ADB_LATEST_CHECK_INTERVAL_S * 1.5
    bin_dir.joinpath("versions.json").write_text(
        json.dumps({f"{key}:adb": "37.0.2", f"{key}:adb:checked_at": stale_at})
    )
    binary_fetch._sidecar_path("adb").write_text(
        json.dumps({"version": "37.0.3", "checked_at": less_stale_at})
    )
    with (
        patch.object(binary_fetch, "_latest_adb_package", lambda: pkg),
        patch.object(
            binary_fetch, "_download", side_effect=AssertionError("no download")
        ),
    ):
        assert binary_fetch.is_binary_current("adb") is True
        assert ensure_binary("adb") == dest
    assert dest.read_bytes() == b"installed 37.0.3 exe"


def test_successful_versions_write_clears_stale_sidecar(bin_dir):
    """Once versions.json is writable again, a successful install must not
    leave a stale sidecar that could later shadow a newer record."""
    import hashlib

    payload = _fake_adb_zip_bytes()
    pkg = Package(
        version="37.0.3",
        url="https://dl.google.com/android/repository/fake.zip",
        checksum=hashlib.sha256(payload).hexdigest(),
        digest_type="sha256",
        kind="zip",
    )
    dest = binary_fetch.install_path("adb")
    dest.parent.mkdir(parents=True, exist_ok=True)
    binary_fetch._sidecar_path("adb").write_text('{"version": "37.0.1"}')
    with patch.object(
        binary_fetch, "_download", side_effect=lambda u, d, desc: d.write_bytes(payload)
    ):
        _download_and_install("adb", pkg, dest)
    assert not binary_fetch._sidecar_path("adb").exists()


def test_recovery_skipped_when_legacy_exe_occupies_path(bin_dir, caplog):
    """With both a stranded staging file and a legacy exe, recovery must
    not attempt mkdir on the occupied path (no spurious warning); the
    normal migration supersedes the stranded copy."""
    import logging

    staging = bin_dir / ".adb.legacy"
    staging.parent.mkdir(parents=True, exist_ok=True)
    staging.write_bytes(b"stranded exe")
    legacy = bin_dir / exe_name("adb")
    legacy.write_bytes(b"legacy exe")
    with caplog.at_level(logging.WARNING, logger="pymordialdroid"):
        binary_fetch._migrate_legacy_layout("adb", binary_fetch.install_path("adb"))
    assert "Could not recover" not in caplog.text
    assert binary_fetch.install_path("adb").read_bytes() == b"legacy exe"
    assert not staging.exists()


def test_redundant_staging_removed_when_dest_present(bin_dir):
    """A stranded staging file alongside an already-installed exe is
    redundant and is removed."""
    dest = binary_fetch.install_path("adb")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(b"installed exe")
    staging = bin_dir / ".adb.legacy"
    staging.write_bytes(b"stranded exe")
    binary_fetch._migrate_legacy_layout("adb", dest)
    assert not staging.exists()
    assert dest.read_bytes() == b"installed exe"


def test_sibling_migration_order_is_sorted(bin_dir):
    """The sibling sweep iterates sorted, independent of readdir order:
    with the directory enumerated in reverse, SDL3 must still be attempted
    before zzz."""
    import pathlib

    legacy = bin_dir / exe_name("scrcpy")
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_bytes(b"legacy scrcpy")
    (bin_dir / "SDL3.dll").write_bytes(b"sdl")
    (bin_dir / "zzz.dll").write_bytes(b"zzz")

    real_iterdir = pathlib.Path.iterdir
    move_order = []

    def reversed_iterdir(self):
        entries = real_iterdir(self)
        return reversed(sorted(entries)) if self == bin_dir else entries

    real_replace = pathlib.Path.replace

    def recording_replace(self, target):
        if self.name.lower().endswith(".dll"):
            move_order.append(self.name)
        return real_replace(self, target)

    with (
        patch.object(pathlib.Path, "iterdir", reversed_iterdir),
        patch.object(pathlib.Path, "replace", recording_replace),
    ):
        binary_fetch._migrate_legacy_layout(
            "scrcpy", binary_fetch.install_path("scrcpy")
        )
    dll_moves = [name for name in move_order]
    assert dll_moves.index("SDL3.dll") < dll_moves.index("zzz.dll")


def test_cache_confirmation_records_confirmed_version(bin_dir):
    """Confirming the cache must record the confirmed version, not just a
    timestamp: after a read-only→writable transition, a bare checked_at
    stamp would let the older versions.json record out-fresh the newer
    sidecar and cost one redundant re-download at the next window."""
    key = binary_fetch.platform_key()
    dest = binary_fetch.install_path("adb")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(b"installed 37.0.3 exe")
    # versions.json: older readable record; sidecar: newer, window-expired.
    stale_at = time.time() - binary_fetch.ADB_LATEST_CHECK_INTERVAL_S * 3
    less_stale_at = time.time() - binary_fetch.ADB_LATEST_CHECK_INTERVAL_S * 1.5
    bin_dir.joinpath("versions.json").write_text(
        json.dumps({f"{key}:adb": "37.0.2", f"{key}:adb:checked_at": stale_at})
    )
    binary_fetch._sidecar_path("adb").write_text(
        json.dumps({"version": "37.0.3", "checked_at": less_stale_at})
    )
    pkg = Package(
        version="37.0.3",
        url="https://dl.google.com/android/repository/fake.zip",
        checksum="a" * 40,
        digest_type="sha1",
        kind="zip",
    )
    with patch.object(binary_fetch, "_latest_adb_package", lambda: pkg):
        assert binary_fetch.is_binary_current("adb") is True
    versions = json.loads((bin_dir / "versions.json").read_text())
    assert versions[f"{key}:adb"] == "37.0.3"  # confirmed version recorded
    assert versions[f"{key}:adb:checked_at"] > stale_at
    assert not binary_fetch._sidecar_path("adb").exists()  # records reconciled
    # And the reconciled record still serves the cache without a download
    # even in the NEXT freshness window: the manifest is re-checked, the
    # confirmed version matches, and no download fires.
    future = time.time() + binary_fetch.ADB_LATEST_CHECK_INTERVAL_S + 60
    with (
        patch.object(binary_fetch.time, "time", lambda: future),
        patch.object(binary_fetch, "_latest_adb_package", lambda: pkg),
        patch.object(
            binary_fetch, "_download", side_effect=AssertionError("no download")
        ),
    ):
        assert binary_fetch.is_binary_current("adb") is True

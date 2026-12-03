"""Unit tests for platform-safe binary resolution in ``config.py``.

The legacy bundled directory contains Windows executables. These tests make
sure a stray Windows artifact cannot shadow a native binary or the downloader
on another platform, without changing Windows behaviour.
"""

import sys
from unittest.mock import patch

import pytest

from pymordialdroid import binary_fetch, config
from pymordialdroid.binary_fetch import BinaryDownloadError, UnsupportedPlatformError
from pymordialdroid.config import _bundled_or_downloaded, _is_native_binary

ELF = b"\x7fELF" + b"\x00" * 12
PE = b"MZ" + b"\x00" * 14
MACHO = b"\xcf\xfa\xed\xfe" + b"\x00" * 12


def test_is_native_binary_by_platform(tmp_path, monkeypatch):
    elf = tmp_path / "adb"
    elf.write_bytes(ELF)
    pe = tmp_path / "adb.exe"
    pe.write_bytes(PE)
    macho = tmp_path / "scrcpy"
    macho.write_bytes(MACHO)

    monkeypatch.setattr(sys, "platform", "linux")
    assert _is_native_binary(elf)
    assert not _is_native_binary(pe)
    assert not _is_native_binary(macho)

    monkeypatch.setattr(sys, "platform", "win32")
    assert _is_native_binary(pe)
    assert not _is_native_binary(elf)

    monkeypatch.setattr(sys, "platform", "darwin")
    assert _is_native_binary(macho)
    assert not _is_native_binary(elf)


def test_is_native_binary_missing_or_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    empty = tmp_path / "empty"
    empty.write_bytes(b"")
    script = tmp_path / "script"
    script.write_bytes(b"#!/bin/sh\nexit 0\n")
    assert not _is_native_binary(tmp_path / "missing")
    assert not _is_native_binary(empty)
    assert _is_native_binary(script)


def test_is_native_binary_follows_symlink(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    target = tmp_path / "native-target"
    target.write_bytes(ELF)
    link = tmp_path / "native-link"
    link.symlink_to(target)
    assert _is_native_binary(link)


def test_windows_still_prefers_bundled_executable(tmp_path, monkeypatch):
    bundle = tmp_path / "bin"
    bundle.mkdir()
    exe = bundle / "adb.exe"
    exe.write_bytes(PE)
    monkeypatch.setattr(sys, "platform", "win32")
    with patch.object(
        binary_fetch, "ensure_binary", side_effect=AssertionError("must not download")
    ):
        assert _bundled_or_downloaded("adb.exe", "adb", bundle) == exe


def test_windows_artifact_does_not_shadow_downloader_on_linux(tmp_path, monkeypatch):
    bundle = tmp_path / "bin"
    bundle.mkdir()
    pe = bundle / "adb.exe"
    pe.write_bytes(PE)
    (bundle / "adb").symlink_to(pe)
    downloaded = tmp_path / "cache" / "adb"
    monkeypatch.setattr(sys, "platform", "linux")
    with (
        patch.object(binary_fetch, "BIN_DIR", tmp_path / "cache"),
        patch.object(binary_fetch, "is_binary_current", return_value=False),
        patch.object(binary_fetch, "ensure_binary", return_value=downloaded) as ensure,
    ):
        assert _bundled_or_downloaded("adb", "adb", bundle) == downloaded
        ensure.assert_called_once_with("adb")


def test_system_binary_fallback_on_unsupported_platform(tmp_path, monkeypatch):
    bundle = tmp_path / "empty"
    bundle.mkdir()
    system = tmp_path / "system" / "adb"
    monkeypatch.setattr(sys, "platform", "linux")
    with (
        patch.object(binary_fetch, "BIN_DIR", tmp_path / "cache"),
        patch.object(binary_fetch, "is_binary_current", return_value=False),
        patch.object(
            binary_fetch,
            "ensure_binary",
            side_effect=UnsupportedPlatformError("no pinned package"),
        ),
        patch.object(config.shutil, "which", return_value=str(system)),
    ):
        assert _bundled_or_downloaded("adb", "adb", bundle) == system


def test_system_binary_fallback_on_download_failure(tmp_path, monkeypatch):
    bundle = tmp_path / "empty"
    bundle.mkdir()
    system = tmp_path / "system" / "scrcpy"
    monkeypatch.setattr(sys, "platform", "linux")
    with (
        patch.object(binary_fetch, "BIN_DIR", tmp_path / "cache"),
        patch.object(binary_fetch, "is_binary_current", return_value=False),
        patch.object(
            binary_fetch,
            "ensure_binary",
            side_effect=BinaryDownloadError(
                "scrcpy", "url", bundle, OSError("offline")
            ),
        ),
        patch.object(config.shutil, "which", return_value=str(system)),
    ):
        assert _bundled_or_downloaded("scrcpy", "scrcpy", bundle) == system


def test_error_reraised_without_system_binary(tmp_path, monkeypatch):
    bundle = tmp_path / "empty"
    bundle.mkdir()
    monkeypatch.setattr(sys, "platform", "linux")
    with (
        patch.object(binary_fetch, "BIN_DIR", tmp_path / "cache"),
        patch.object(binary_fetch, "is_binary_current", return_value=False),
        patch.object(
            binary_fetch,
            "ensure_binary",
            side_effect=UnsupportedPlatformError("no pinned package"),
        ),
        patch.object(config.shutil, "which", return_value=None),
        pytest.raises(UnsupportedPlatformError),
    ):
        _bundled_or_downloaded("adb", "adb", bundle)


def test_bundled_or_downloaded_uses_per_binary_cache_layout(tmp_path, monkeypatch):
    """The cached pre-check must look in bin/<name>/ (the per-binary layout
    install_path returns), not the legacy shared bin/ root."""
    import hashlib
    import io
    import zipfile

    from pymordialdroid.binary_fetch import Package, _download_and_install

    monkeypatch.setattr(binary_fetch, "BIN_DIR", tmp_path / "bin")
    monkeypatch.setattr(
        binary_fetch, "VERSIONS_FILE", tmp_path / "bin" / "versions.json"
    )
    monkeypatch.setattr(sys, "platform", "linux")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("platform-tools/adb", b"cached exe")
    payload = buffer.getvalue()
    pkg = Package(
        version="37.0.3",
        url="https://dl.google.com/android/repository/fake.zip",
        checksum=hashlib.sha256(payload).hexdigest(),
        digest_type="sha256",
        kind="zip",
    )
    with patch.object(
        binary_fetch, "_download", side_effect=lambda u, d, desc: d.write_bytes(payload)
    ):
        _download_and_install("adb", pkg, binary_fetch.install_path("adb"))

    assert binary_fetch.install_path("adb").exists()
    with (
        patch.object(binary_fetch, "is_binary_current", return_value=True),
        patch.object(
            binary_fetch, "ensure_binary", side_effect=AssertionError("no re-download")
        ),
    ):
        resolved = _bundled_or_downloaded("adb", "adb")
    assert resolved == binary_fetch.install_path("adb")

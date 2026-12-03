"""First-run binary downloader for adb/scrcpy (issue #1).

Keeps adb and scrcpy out of git. On first use (or whenever
``resolve_system_config`` cannot find a binary), PymordialDroid downloads
the current release into ``~/.pymordialdroid/bin/<name>/`` (one directory
per binary, so runtime DLLs and the scrcpy-server blob never collide
across packages) and verifies its checksum before use. Explicit
overrides (``adb_path``/``scrcpy_path`` in config.json, or the matching
constructor args) always take precedence and never trigger a download.

adb always tracks the latest platform-tools release: the version, archive
URL, and checksum are resolved at download time from Google's repository
manifest (``repository2-3.xml``), so a new platform-tools release is picked
up automatically without a code change. A cached adb is re-verified against
the manifest at most once per ``ADB_LATEST_CHECK_INTERVAL_S``; an
unreachable manifest is stamped the same way so a blackholed network does
not retry on every launch, and the cached binary stays in use (stale but
functional) either way. scrcpy stays pinned: bump
``SCRCPY_VERSION`` (and the SHA-256 values) to trigger a re-download for
every user.

License caveat: scrcpy is GPLv2. This module *downloads* the binary at
runtime instead of bundling it; the distribution itself carries no
scrcpy code, and driving it over subprocess/socket is arms-length (mere
aggregation). If a distribution model needs certainty, the offline path
below prints exact manual-install instructions (zero license surface),
and counsel should confirm the interpretation before this is wired into
any installer or release automation.
"""

from __future__ import annotations

import hashlib
import json
import logging
import platform
import shutil
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path

from rich.progress import BarColumn, DownloadColumn, Progress, TransferSpeedColumn

from .config import DATA_DIR

log = logging.getLogger("pymordialdroid")

BIN_DIR = DATA_DIR / "bin"
VERSIONS_FILE = BIN_DIR / "versions.json"

SCRCPY_VERSION = "4.1"

# adb tracks the latest platform-tools release. Google publishes the
# current revision with per-host archive URLs and sha1 checksums in the
# repository manifest; the download base serves the archives next to it.
# Trust note: archive and digest come from the same TLS-protected origin,
# which catches transport corruption but is not a second, offline trust
# anchor like a source-reviewed sha256 pin would be.
ADB_MANIFEST_URL = "https://dl.google.com/android/repository/repository2-3.xml"
ADB_DOWNLOAD_BASE = "https://dl.google.com/android/repository/"
# Human-facing fallback for offline-without-cache errors (the manifest is
# XML, not something a user can "extract a binary from").
ADB_MANUAL_URL = "https://developer.android.com/tools/releases/platform-tools"

# How often a cached adb is re-verified against the manifest. Within this
# window the cached binary is trusted without a network round trip; the
# same window applies after a failed check, so a blackholed network does
# not retry on every launch.
ADB_LATEST_CHECK_INTERVAL_S = 24 * 3600

# In-process memo for the manifest lookup: (resolved_at, package). Expires
# after ADB_LATEST_CHECK_INTERVAL_S so a long-lived process re-resolves
# instead of comparing against a stale snapshot forever.
_LATEST_ADB_MEMO: dict[str, tuple[float, Package]] = {}

# Manifest <host-os> values by sys.platform.
_ADB_HOST_OS = {
    "win32": "windows",
    "darwin": "macosx",
    "linux": "linux",
}


@dataclass(frozen=True)
class Package:
    """One downloadable archive that provides one or more binaries."""

    version: str
    url: str
    checksum: str
    digest_type: str  # "sha256" or "sha1"
    kind: str  # "zip" or "tar.gz"
    size: int | None = None  # advertised archive size in bytes, when known


# Pinned per-platform scrcpy packages. SHA-256 values verified against
# https://github.com/Genymobile/scrcpy/releases/download/v4.1/SHA256SUMS.txt.
# Bump a version here to trigger a re-download for every user.
_PACKAGES: dict[str, dict[str, Package]] = {
    "win32": {
        # The scrcpy win64 zip ships adb.exe, AdbWinApi.dll and scrcpy.exe.
        "scrcpy": Package(
            version=SCRCPY_VERSION,
            url="https://github.com/Genymobile/scrcpy/releases/download/v4.1/scrcpy-win64-v4.1.zip",
            checksum="5b12172b3264b2889f4583ee64752ce832e29bc8b1089dca81093459697165db",
            digest_type="sha256",
            kind="zip",
        ),
    },
    "darwin-arm64": {
        "scrcpy": Package(
            version=SCRCPY_VERSION,
            url="https://github.com/Genymobile/scrcpy/releases/download/v4.1/scrcpy-macos-aarch64-v4.1.tar.gz",
            checksum="20fd47c9014dd5e0fa77091f3cb7adbda8445a360c4584aeaa0150b5b3988ff3",
            digest_type="sha256",
            kind="tar.gz",
        ),
    },
    "darwin-x86_64": {
        "scrcpy": Package(
            version=SCRCPY_VERSION,
            url="https://github.com/Genymobile/scrcpy/releases/download/v4.1/scrcpy-macos-x86_64-v4.1.tar.gz",
            checksum="ee2a7223bc8dbdc4f482db1134bcf441178dafb833492b71ca4c22090c58ce72",
            digest_type="sha256",
            kind="tar.gz",
        ),
    },
    "linux-x86_64": {
        "scrcpy": Package(
            version=SCRCPY_VERSION,
            url="https://github.com/Genymobile/scrcpy/releases/download/v4.1/scrcpy-linux-x86_64-v4.1.tar.gz",
            checksum="ad56ae8bfeedf41e824945c11dbf55fcb092b3e615b9b486f48a50e30d389635",
            digest_type="sha256",
            kind="tar.gz",
        ),
    },
}


class BinaryFetchError(Exception):
    """Base error for first-run binary downloads."""


class UnsupportedPlatformError(BinaryFetchError):
    """Raised when no pinned package exists for this platform."""


class ChecksumError(BinaryFetchError):
    """Raised when a downloaded archive fails digest verification."""


class ManifestError(BinaryFetchError):
    """Raised when Google's repository manifest cannot be fetched or parsed."""


class BinaryDownloadError(BinaryFetchError):
    """Raised when a binary cannot be downloaded.

    Carries manual-install instructions so the failure is loud and
    actionable instead of a bare network traceback.
    """

    def __init__(self, name: str, url: str, dest: Path, cause: Exception) -> None:
        self.name = name
        self.url = url
        self.dest = dest
        self.cause = cause
        super().__init__(manual_instructions(name, url, dest, cause))


def exe_name(name: str) -> str:
    """Platform executable filename for a binary name."""
    return f"{name}.exe" if sys.platform == "win32" else name


def platform_key() -> str:
    """Normalize this machine to one of the pinned package keys."""
    machine = platform.machine().lower()
    if sys.platform == "win32":
        return "win32"
    if sys.platform == "darwin":
        if machine in ("arm64", "aarch64"):
            return "darwin-arm64"
        if machine in ("x86_64", "amd64"):
            return "darwin-x86_64"
    if sys.platform.startswith("linux") and machine in ("x86_64", "amd64"):
        return "linux-x86_64"
    raise UnsupportedPlatformError(
        f"No pinned adb/scrcpy package for {sys.platform}/{platform.machine()}. "
        "Install platform-tools and scrcpy manually and point "
        '"adb_path"/"scrcpy_path" in ~/.pymordialdroid/config.json at them.'
    )


def manual_instructions(name: str, url: str, dest: Path, cause: Exception) -> str:
    """Human-readable fallback printed when a download fails."""
    return (
        f"Could not download {name} ({cause}).\n"
        "Manual install:\n"
        f"  1. Download: {url}\n"
        f"  2. Extract the {exe_name(name)} binary and place it at: {dest}\n"
        '  Or set "adb_path"/"scrcpy_path" in ~/.pymordialdroid/config.json '
        "to point at binaries you already have."
    )


def _is_current(name: str) -> bool:
    """True when the cached binary matches the currently-wanted version.

    scrcpy: the recorded version equals the pinned ``SCRCPY_VERSION``.
    adb: the recorded version equals the latest platform-tools revision
    from Google's manifest, re-verified at most once per
    ``ADB_LATEST_CHECK_INTERVAL_S`` (online) or per manifest-failure stamp
    (offline). Crucially this is a pure predicate on the update-pending
    path: no timestamp is written when an update is due, so the caller's
    follow-up ``ensure_binary`` still sees the update and downloads it.
    """
    key = platform_key()
    dest = install_path(name)
    if not dest.is_file():
        return False
    recorded = _recorded_version(key, name)
    if not recorded:
        return False
    if name == "adb":
        return _adb_is_current(key, recorded)
    return recorded == _PACKAGES[key][name].version


def _adb_is_current(key: str, recorded: str) -> bool:
    """Re-verify a cached adb against the latest platform-tools release.

    The recorded version is updated solely by an install and by cache
    confirmations (below), so it always matches the binary on disk. Stamps
    are written only when the cache is confirmed or the manifest is
    unreachable (``manifest_failed_at``) — never while an update is
    pending, which is what keeps the ``is_binary_current`` →
    ``ensure_binary`` sequence in ``config.py`` honest. The install-time
    sidecar timestamp counts as a last check when versions.json is
    unwritable.
    """
    versions = _recorded_versions()
    sidecar_checked_at = _read_sidecar("adb").get("checked_at", 0)
    last_check = max(
        versions.get(f"{key}:adb:checked_at", 0),
        versions.get(f"{key}:adb:manifest_failed_at", 0),
        sidecar_checked_at if isinstance(sidecar_checked_at, (int, float)) else 0,
    )
    if time.time() - last_check < ADB_LATEST_CHECK_INTERVAL_S:
        return True
    try:
        latest = _latest_adb_package()
    except ManifestError as exc:
        log.warning("adb update check failed; keeping cached binary: %s", exc)
        _stamp(key, "adb:manifest_failed_at", time.time())
        return True
    if recorded == latest.version:
        # Confirm the cache by recording the confirmed version itself —
        # not just a timestamp. A bare timestamp would let an older
        # versions.json version out-fresh a newer sidecar record after a
        # read-only→writable transition, costing one redundant re-download
        # at the next window; recording the version (which also drops a
        # stale sidecar) keeps the two records consistent.
        _record("adb", recorded)
        return True
    return False  # update pending: leave unstamped so ensure_binary downloads


def _stamp(key: str, suffix: str, value: float) -> None:
    """Record one timestamp field in versions.json.

    Best-effort: a read-only data dir must not turn a harmless bookkeeping
    write into a startup failure; the next successful install re-stamps.
    """
    recorded = _recorded_versions()
    recorded[f"{key}:{suffix}"] = value
    try:
        VERSIONS_FILE.write_text(json.dumps(recorded, indent=2))
    except OSError as exc:
        log.warning("Could not update %s: %s", VERSIONS_FILE, exc)


def _recorded_versions() -> dict:
    """The versions.json contents (empty when absent, corrupt, or not an object)."""
    if not VERSIONS_FILE.exists():
        return {}
    try:
        recorded = json.loads(VERSIONS_FILE.read_text())
    except (OSError, ValueError):
        return {}
    return recorded if isinstance(recorded, dict) else {}


def _sidecar_path(name: str) -> Path:
    """Per-binary version marker, written when versions.json is unwritable."""
    return install_path(name).parent / ".installed"


def _read_sidecar(name: str) -> dict:
    """The ``.installed`` sidecar contents (empty when absent or corrupt)."""
    sidecar = _sidecar_path(name)
    if not sidecar.is_file():
        return {}
    try:
        recorded = json.loads(sidecar.read_text())
    except (OSError, ValueError):
        return {}
    return recorded if isinstance(recorded, dict) else {}


def _recorded_version(key: str, name: str) -> str | None:
    """The installed version: the fresher of versions.json and the sidecar.

    The sidecar is written only when a versions.json write failed, so when
    both records exist the newer one wins — otherwise an older readable
    versions.json record (from before the file became unwritable) would
    mask a newer sidecar install and force a redundant re-download each
    freshness window.
    """
    versions = _recorded_versions()
    versions_version = versions.get(f"{key}:{name}")
    sidecar = _read_sidecar(name)
    sidecar_version = sidecar.get("version")
    if not versions_version:
        return sidecar_version
    if not sidecar_version:
        return versions_version
    versions_at = versions.get(f"{key}:{name}:checked_at", 0)
    sidecar_at = sidecar.get("checked_at", 0)
    if isinstance(sidecar_at, (int, float)) and sidecar_at > versions_at:
        return sidecar_version
    return versions_version


def _record(name: str, version: str) -> None:
    """Record the installed version (and its check time).

    Best-effort: the binary on disk is usable even if the bookkeeping
    write fails; an unrecorded install is simply re-checked (and possibly
    re-downloaded) on the next run. When versions.json is unwritable the
    version is recorded to a per-binary ``.installed`` sidecar instead, so
    a read-only shared file does not cause a re-download on every launch.
    A successful shared write drops any stale sidecar left by an earlier
    read-only spell. ``checked_at`` is recorded for every binary so the
    sidecar-vs-versions freshness comparison works for scrcpy too.
    """
    checked_at = time.time()
    recorded = _recorded_versions()
    recorded[f"{platform_key()}:{name}"] = version
    recorded[f"{platform_key()}:{name}:checked_at"] = checked_at
    try:
        VERSIONS_FILE.write_text(json.dumps(recorded, indent=2))
    except OSError as exc:
        log.warning("Could not update %s: %s", VERSIONS_FILE, exc)
        try:
            sidecar = _sidecar_path(name)
            sidecar.parent.mkdir(parents=True, exist_ok=True)
            sidecar.write_text(
                json.dumps({"version": version, "checked_at": checked_at}, indent=2)
            )
        except OSError as sidecar_exc:
            log.warning("Could not write %s either: %s", sidecar, sidecar_exc)
        return
    sidecar = _sidecar_path(name)
    if sidecar.is_file():
        try:
            sidecar.unlink()
        except OSError as exc:
            log.warning("Could not remove stale %s: %s", sidecar, exc)


def _latest_adb_package() -> Package:
    """Resolve the latest platform-tools release for this host.

    Parses Google's repository manifest and returns the newest
    ``platform-tools`` archive for the current host OS, with the revision
    as version, Google's published sha1 as checksum, and the archive size
    for a cheap pre-digest integrity check. Results are memoized per
    process so the ``is_binary_current`` → ``ensure_binary`` sequence
    fetches the manifest once. Raises ManifestError when the manifest
    cannot be fetched or parsed, or yields no usable archive.
    """
    if "pkg" in _LATEST_ADB_MEMO:
        resolved_at, pkg = _LATEST_ADB_MEMO["pkg"]
        if time.time() - resolved_at < ADB_LATEST_CHECK_INTERVAL_S:
            return pkg  # memo hit: one fetch per is_current → ensure sequence
    host_os = _ADB_HOST_OS[_host_platform()]
    try:
        with urllib.request.urlopen(ADB_MANIFEST_URL, timeout=30) as resp:
            tree = ET.fromstring(resp.read())
    except (urllib.error.URLError, OSError, ET.ParseError) as exc:
        raise ManifestError(f"Cannot fetch {ADB_MANIFEST_URL}: {exc}") from exc

    # The manifest binds all namespaces to prefixes (sdk:, common:, ...),
    # so unprefixed child tags parse without a namespace in ElementTree.
    for pkg in tree.iter("remotePackage"):
        if pkg.get("path") != "platform-tools":
            continue
        if pkg.find("obsolete") is not None:
            continue
        revision = pkg.find("revision")
        if revision is None:
            continue
        major = revision.findtext("major")
        minor = revision.findtext("minor")
        micro = revision.findtext("micro")
        if major is None:
            continue
        version = ".".join(part for part in (major, minor, micro) if part is not None)
        for archive in pkg.iter("archive"):
            complete = archive.find("complete")
            if complete is None:
                continue
            if archive.findtext("host-os") != host_os:
                continue
            url = complete.findtext("url")
            checksum = complete.findtext("checksum")
            if not url or not checksum:
                continue
            if complete.find("checksum").get("type", "sha1").lower() != "sha1":
                continue  # refuse a digest we are not set up to verify
            parsed = urllib.parse.urlparse(url)
            if parsed.scheme or parsed.netloc or url.startswith("/") or ".." in url:
                log.warning(
                    "Manifest advertises a non-filename platform-tools url %r; ignoring",
                    url,
                )
                continue
            size_text = complete.findtext("size")
            size = int(size_text) if size_text and size_text.isdigit() else None
            resolved = Package(
                version=version,
                url=ADB_DOWNLOAD_BASE + url,
                checksum=checksum,
                digest_type="sha1",
                kind="zip",
                size=size,
            )
            _LATEST_ADB_MEMO["pkg"] = (time.time(), resolved)
            return resolved
    raise ManifestError(
        f"No platform-tools archive for host OS {host_os!r} in {ADB_MANIFEST_URL}"
    )


def _host_platform() -> str:
    """sys.platform normalized to the manifest lookup keys."""
    if sys.platform == "win32":
        return "win32"
    if sys.platform == "darwin":
        return "darwin"
    if sys.platform.startswith("linux"):
        return "linux"
    raise UnsupportedPlatformError(
        f"Unsupported host platform: {sys.platform} ({platform.machine()})"
    )


def _digest_of(path: Path, digest_type: str) -> str:
    """Hex digest of a file using the package's digest type."""
    algorithm = {"sha256": hashlib.sha256, "sha1": hashlib.sha1}[digest_type]
    digest = algorithm()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _download(url: str, dest: Path, desc: str) -> None:
    """Stream a URL to disk with a rich progress bar."""
    with urllib.request.urlopen(url, timeout=60) as resp, open(dest, "wb") as f:
        total = resp.headers.get("Content-Length")
        total = int(total) if total else None
        with Progress(
            "[progress.description]{task.description}",
            BarColumn(),
            DownloadColumn(),
            TransferSpeedColumn(),
        ) as progress:
            task = progress.add_task(f"Downloading {desc}", total=total)
            while chunk := resp.read(65536):
                f.write(chunk)
                progress.update(task, advance=len(chunk))


def _extract(archive: Path, kind: str, into: Path) -> None:
    if kind == "zip":
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(into)
    elif kind == "tar.gz":
        with tarfile.open(archive, "r:gz") as tf:
            tf.extractall(into, filter="data")
    else:  # pragma: no cover - table only contains zip/tar.gz
        raise BinaryFetchError(f"Unknown archive kind: {kind}")


def _find_exe(root: Path, exe: str) -> Path | None:
    """Locate the executable inside an extracted archive tree."""
    for candidate in root.rglob(exe):
        if candidate.is_file():
            return candidate
    return None


def _download_and_install(name: str, pkg: Package, dest: Path) -> None:
    exe = exe_name(name)
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise BinaryDownloadError(name, pkg.url, dest, exc) from exc
    with tempfile.TemporaryDirectory(prefix="pymordialdroid-dl-") as tmp:
        tmpdir = Path(tmp)
        archive = tmpdir / f"{name}.{pkg.kind}"
        try:
            _download(pkg.url, archive, f"{name} {pkg.version}")
        except (urllib.error.URLError, OSError) as exc:
            raise BinaryDownloadError(name, pkg.url, dest, exc) from exc
        if pkg.size is not None and archive.stat().st_size != pkg.size:
            raise ChecksumError(
                f"Size mismatch for {name} {pkg.version}: "
                f"expected {pkg.size} bytes, got {archive.stat().st_size}. "
                "The download may be corrupt or tampered with; refusing to install."
            )
        actual = _digest_of(archive, pkg.digest_type)
        label = pkg.digest_type.upper().replace("SHA", "SHA-")
        if actual != pkg.checksum:
            raise ChecksumError(
                f"{label} mismatch for {name} {pkg.version}: "
                f"expected {pkg.checksum}, got {actual}. "
                "The download may be corrupt or tampered with; refusing to install."
            )
        staged = tmpdir / "extracted"
        staged.mkdir()
        _extract(archive, pkg.kind, staged)
        found = _find_exe(staged, exe)
        if found is None:
            raise BinaryFetchError(
                f"Downloaded {name} {pkg.version} but found no {exe} inside the archive."
            )
        shutil.copy2(found, dest)
        # Windows archives ship runtime DLLs (AdbWinApi.dll for adb.exe,
        # SDL/ffmpeg DLLs for scrcpy.exe) next to the executable; without
        # them the copied exe cannot load. Copy every sibling DLL into
        # this binary's own directory so packages cannot overwrite each
        # other's runtimes.
        for sibling in found.parent.iterdir():
            if sibling.suffix.lower() == ".dll":
                shutil.copy2(sibling, dest.parent / sibling.name)
        # scrcpy archives ship the scrcpy-server blob; live_stream looks
        # for it next to the binary.
        server_blob = found.parent / "scrcpy-server"
        if server_blob.is_file():
            shutil.copy2(server_blob, dest.parent / server_blob.name)
        if sys.platform != "win32":
            dest.chmod(dest.stat().st_mode | 0o111)
    _record(name, pkg.version)


def is_binary_current(name: str) -> bool:
    """Public check used by config resolution before any download."""
    return _is_current(name)


def install_path(name: str) -> Path:
    """Where binary ``name`` is installed: its own directory under BIN_DIR."""
    return BIN_DIR / name / exe_name(name)


_ADB_RUNTIME_DLLS = ("adbwinapi.dll", "adbwinusbapi.dll")

# Human-facing fallback for scrcpy offline/migration errors.
SCRCPY_MANUAL_URL = "https://github.com/Genymobile/scrcpy/releases"


def _manual_url(name: str) -> str:
    """The download page a user should consult for binary ``name``."""
    return ADB_MANUAL_URL if name == "adb" else SCRCPY_MANUAL_URL


def _undo_moves(moved: list[tuple[Path, Path]]) -> None:
    """Roll back completed migration moves, newest first (best-effort)."""
    for src, target in reversed(moved):
        try:
            target.replace(src)
        except OSError as undo_exc:
            log.warning(
                "Could not undo migration move %s -> %s: %s", target, src, undo_exc
            )


def _migrate_siblings(
    name: str, target_dir: Path, moved: list[tuple[Path, Path]]
) -> None:
    """Move ``name``'s legacy siblings from bin/ root into ``target_dir``.

    Iterates sorted, so the migration order — and any test failure
    injection that depends on it — is deterministic.

    Intended adoption behavior: because the completion sweep runs whenever
    the exe is installed (see ``_migrate_legacy_layout``), matching
    siblings parked at bin/ root are adopted into ``bin/<name>/`` on the
    next call. The match sets are narrow, not "any file": for adb only the
    runtime pair (``AdbWinApi.dll``, ``AdbWinUsbApi.dll``); for scrcpy any
    ``*.dll`` plus ``scrcpy-server`` — except the ADB runtime pair while a
    legacy adb exe (``adb.exe``/``adb``) still occupies bin/ root, which
    keeps an unmigrated adb loadable (e.g. when ``adb_path`` is overridden).
    Harmless in the normal layout; only surprising if something else
    legitimately keeps matching files there.
    """
    for sibling in sorted(BIN_DIR.iterdir()):
        if not sibling.is_file():
            continue
        lower = sibling.name.lower()
        if name == "adb" and lower in _ADB_RUNTIME_DLLS:
            target = target_dir / sibling.name
            sibling.replace(target)
            moved.append((sibling, target))
        elif name == "scrcpy" and (lower.endswith(".dll") or lower == "scrcpy-server"):
            # ADB runtime DLLs belong to the legacy adb.exe; if it has not
            # been migrated yet (e.g. adb_path override skips adb), leave
            # them so that install keeps loading.
            if lower in _ADB_RUNTIME_DLLS and (
                (BIN_DIR / "adb.exe").is_file() or (BIN_DIR / exe_name("adb")).is_file()
            ):
                continue
            target = target_dir / sibling.name
            sibling.replace(target)
            moved.append((sibling, target))


def _migrate_legacy_layout(name: str, dest: Path) -> None:
    """Move a pre-per-binary install into ``bin/<name>/``.

    #27 installed straight into ``bin/`` (``bin/adb`` — a file on POSIX —
    or ``bin/adb.exe`` plus DLLs on Windows). The per-binary layout needs
    ``bin/<name>/`` to be a directory; without migration, upgrading crashed
    ``mkdir`` with an uncaught ``FileExistsError`` (POSIX) or silently
    re-downloaded and orphaned the cache (Windows). Migration keeps the
    cached binary — and its Windows runtime DLLs / scrcpy-server blob —
    working across the upgrade, offline included.

    A failed migration is rolled back best-effort: every completed move is
    undone (siblings back to ``bin/``, exe back to the legacy path, or to
    its new home when the POSIX collision turned that path into the install
    directory). Because that collision path leaves ``bin/<name>`` as a
    directory, a later call finishes the job by migrating any siblings the
    rollback returned to ``bin/`` — the retry is unconditional, not
    dependent on a legacy exe still existing. A stranded
    ``bin/.<name>.legacy`` staging file from a previous failed run is
    recovered or discarded on the next call.

    Known limit of that best-effort contract: if the completion sweep
    persistently fails (e.g. permissions), a Windows adb can remain
    installed without its runtime DLLs while the cache reports current —
    the warning is logged, but the binary fails at exec with a loader
    error rather than surfacing the manual-install message.
    """
    staging = BIN_DIR / f".{name}.legacy"
    if staging.is_file():
        if dest.is_file():
            # The exe already sits at its new home; the stranded staging
            # copy from an earlier failed run is redundant.
            try:
                staging.unlink()
            except OSError as exc:
                log.warning("Could not remove stranded %s: %s", staging, exc)
        elif not dest.parent.exists() or dest.parent.is_dir():
            # Recover: finish moving the stranded exe to its new home. When
            # a legacy exe still occupies bin/<name>, skip this — the normal
            # migration below supersedes the stranded copy.
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                if not dest.is_file():
                    staging.replace(dest)
            except OSError as exc:
                log.warning("Could not recover stranded %s: %s", staging, exc)

    legacy_exe = BIN_DIR / exe_name(name)
    if not legacy_exe.is_file():
        if dest.is_file():
            # The exe is already installed (e.g. restored to its new home
            # after a POSIX-collision rollback). Finish migrating any of
            # its siblings the rollback returned to bin/ root. Best-effort:
            # rolled back and warned, never raised — the installed binary
            # itself is fine.
            moved: list[tuple[Path, Path]] = []
            try:
                _migrate_siblings(name, dest.parent, moved)
            except OSError as exc:
                _undo_moves(moved)
                log.warning("Could not finish migrating siblings for %s: %s", name, exc)
        return

    moved = []
    try:
        legacy_exe.replace(staging)
        dest.parent.mkdir(parents=True, exist_ok=True)
        staging.replace(dest)
        moved.append((staging, dest))  # undo: exe back to staging for restore
        _migrate_siblings(name, dest.parent, moved)
    except OSError as exc:
        _undo_moves(moved)
        # Restore the legacy exe: back to its old path, or — when the POSIX
        # collision turned that path into the install directory — to its
        # new home.
        if staging.is_file():
            restored = False
            for restore_target in (legacy_exe, dest):
                if restore_target.is_dir():
                    continue
                try:
                    staging.replace(restore_target)
                    restored = True
                    break
                except OSError as restore_exc:
                    log.warning(
                        "Could not restore legacy %s to %s: %s",
                        legacy_exe,
                        restore_target,
                        restore_exc,
                    )
            if not restored:
                log.warning(
                    "Could not restore legacy %s after failed migration; "
                    "it is left at %s",
                    legacy_exe,
                    staging,
                )
        raise BinaryDownloadError(name, _manual_url(name), dest, exc) from exc


def ensure_binary(name: str) -> Path:
    """Return a usable path for ``name`` (``"adb"`` or ``"scrcpy"``).

    adb resolves to the latest platform-tools release from Google's
    repository manifest; scrcpy resolves to the pinned release. A cached
    download is used when it matches the wanted version (adb re-verifies
    against the manifest at most once per ``ADB_LATEST_CHECK_INTERVAL_S``
    and is kept in use while the manifest is unreachable). Downloads +
    verify on first run. Raises BinaryDownloadError (with manual-install
    instructions) when a download fails and no cached binary exists.
    """
    if name not in ("adb", "scrcpy"):
        raise ValueError(f"Unknown binary: {name!r}")
    key = platform_key()  # raises UnsupportedPlatformError early
    dest = install_path(name)
    _migrate_legacy_layout(name, dest)
    if dest.is_file() and _is_current(name):
        return dest
    if name == "adb":
        versions = _recorded_versions()
        failed_at = versions.get(f"{key}:adb:manifest_failed_at", 0)
        if dest.is_file() and time.time() - failed_at < ADB_LATEST_CHECK_INTERVAL_S:
            return dest  # a recent manifest failure was already logged; keep cache
        try:
            pkg = _latest_adb_package()
        except ManifestError as exc:
            if dest.is_file():
                log.warning(
                    "adb update check failed; keeping cached binary at %s: %s",
                    dest,
                    exc,
                )
                _stamp(key, "adb:manifest_failed_at", time.time())
                return dest  # stale but usable; manifest unreachable
            raise BinaryDownloadError(name, ADB_MANUAL_URL, dest, exc) from exc
    else:
        pkg = _PACKAGES[key][name]
    _download_and_install(name, pkg, dest)
    return dest

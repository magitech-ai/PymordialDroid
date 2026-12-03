# Configuration

## `~/.pymordialdroid/`

PymordialDroid keeps all runtime state under `~/.pymordialdroid/`
(`%USERPROFILE%\.pymordialdroid\` on Windows; the `DATA_DIR` constant in
`pymordialdroid.config`):

| File | Written by | Contents |
|---|---|---|
| `config.json` | you | `default_pin`, binary path overrides |
| `fleet_inventory.json` | FleetCommander | device records: serial, ip, port, name, pin |
| `viewer_layout.json` | FleetCommander | open-viewer states for session restore |
| `bin/` | binary fetcher | downloaded `adb`/`scrcpy` binaries + `versions.json` |

## Environment variables

| Variable | Where used | Meaning |
|---|---|---|
| `DEVICE_PIN` | `get_default_pin()` | Lock-screen PIN for auto-unlock |
| `PYMORTIALDROID_PIN` | `get_default_pin()` | Same, checked second |

A `.env` in the working directory is loaded automatically (`load_dotenv`).
Resolution order: `config.json` → `DEVICE_PIN` → `PYMORTIALDROID_PIN` →
default `"1234"`. Because that default is a weak PIN, always set an
explicit pin for real devices.

## Binary resolution

`adb` and `scrcpy` resolve in this order:

1.  Explicit overrides in `~/.pymordialdroid/config.json` (via
    `resolve_system_config(adb_override=..., scrcpy_override=...,
    tesseract_override=...)`).
2.  System binaries on `PATH`.
3.  The pinned download (scrcpy 4.1, platform-tools 36.0.0) fetched into
    `~/.pymordialdroid/bin/` with SHA-256 verification on first use.

If no source is available for the current platform, `resolve_system_config`
raises `UnsupportedPlatformError`; failed downloads raise
`BinaryDownloadError` with manual-install instructions.

## `SystemConfig`

The resolved paths land in a pydantic `SystemConfig`:

| Field | Meaning |
|---|---|
| `adb_bin_path` | adb executable (required) |
| `scrcpy_bin_path` | scrcpy executable (required) |
| `tesseract_bin_path` | OCR binary (optional) |
| `adb_key_path` | RSA keypair for ADB auth (default `~/.android/adbkey`; generated on first use) |

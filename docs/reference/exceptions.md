# Exceptions Reference

PymordialDroid defines one custom exception family (binary provisioning) and
otherwise signals failures through builtins or `None`/`False` returns.

## Binary provisioning

| Exception | Raised by | Meaning |
|---|---|---|
| `BinaryFetchError` | *(base)* | Root of the first-run binary download errors |
| `UnsupportedPlatformError` | `platform_key()` / `resolve_system_config()` | No pinned package for this platform and no system binary |
| `ChecksumError` | `_download_and_install` | SHA-256 mismatch on a downloaded binary |
| `BinaryDownloadError` | `ensure_binary()` | Download failed; message carries manual-install instructions |

## Common builtins

| Exception | Where |
|---|---|
| `ValueError` | `AndroidApp` empty name/package; invalid `denoise` mode; `precise_drag(steps < 1)`; `validate_scid` / `build_touch_packet` / `set_screen_size` range checks; unloadable images; invalid bit-rate strings |
| `RuntimeError` | `AndroidApp.open/close/wait_until_ready` with no attached controller; `held_touch` with no touch backend; scrcpy control daemon start failure; PyAV missing for `H264StreamParser` |
| `TimeoutError` | `wait_for_load` timeout (emulator stays `LOADING` so the wait can be retried) |

Most connection/command paths on `Phone`, `FleetCommander`, and `AdbDevice`
return `None`/`False` and log warnings instead of raising.

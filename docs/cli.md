# CLI Reference

`pymordialdroid` ships one console command with 13 subcommands (also
runnable as `python -m pymordialdroid`). With no subcommand it launches the
interactive fleet TUI.

Global option: `-v` / `--verbose` — enable DEBUG logging (place it before
the subcommand).

## Device targeting

Most subcommands accept `--device/-d`. The value is resolved by
`_resolve_phones` in this order:

*   a **0-based rank** as shown by `pymordialdroid list`,
*   an **IP** (`192.168.137.101`),
*   an **`ip:port`** pair (`192.168.137.101:5555`),
*   a **serial**, or a **device name**.

Omitted, the operation applies to **all** registered devices.

## Commands

### `tui` (default)

Launches the interactive Fleet Commander dashboard (device table, battery,
latency, activity feed, keyboard-driven flows for scan/add/remove/record).
Windows: arrow-key navigation via `msvcrt`.

### `list` (aliases: `devices`, `ls`)

Print the registered inventory table.

### `add <device>`

Register a device. `device` is an IP or `ip:port`.

| Option | Meaning |
|---|---|
| `--port/-p` | Port when the address has no `:port` (default 5555) |
| `--name/-n` | Friendly name |
| `--pin` | Lock-screen PIN for auto-unlock |
| `--serial/-s` | USB serial |

### `remove <identifier>` (alias: `rm`)

Remove a device by IP, serial, or name.

### `record {start,stop,evidence}`

| Option | Meaning |
|---|---|
| `--device/-d` | Target (default: all) |
| `--output-dir` | Where recordings land |
| `--show-touches` | Overlay touch indicators |
| `--time-limit` | Max recording seconds (`start`) |
| `--duration` | Seconds for `evidence` (default 60) |

`evidence` records and then stops, returning the file path.

### `feed {start,stop}`

Headless screen feeds (no viewer window) for programmatic frame access.

| Option | Meaning |
|---|---|
| `--device/-d` | Target (default: all) |
| `--max-size` | Frame size cap (default 960) |
| `--max-fps` | FPS cap (default 30) |
| `--new-display` | Virtual display size, e.g. `1920x1080` |
| `--backend` | `live` (H.264 stream, default) or `mkv` |

### `screenshot`

Capture screenshots. `--device/-d` (default: all), `--output-dir` (default
`.`).

### `find-text <phrase>`

Fleet-wide OCR search for a phrase. `--device/-d`.

### `open-app <app_name> <package_name>`

Launch an app on the target device(s). `--device/-d`.

### `close-app <package_name>`

Force-stop an app. `--device/-d`.

### `health`

Per-device health: connection state, battery, last action. `--device/-d`.

### `run-command <command>`

Run an adb shell command on the target device(s) and print the output.
`--device/-d`.

### `check-text <phrase>`

Fleet-wide OCR presence check for a phrase. `--device/-d`.

## Exit codes

Commands exit `1` on failure paths (device resolution, operation failure);
`0` otherwise.

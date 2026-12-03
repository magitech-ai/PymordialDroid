# Getting Started

## Prerequisites

*   **Host**: Windows is the primary target (viewer tiling and the TUI keyboard handling are Windows-specific); Linux/macOS work for headless and API usage.
*   **Devices**: physical Android phones reachable via USB or wireless ADB (TCP/IP port 5555). For wireless fleets, devices must be on a network the host can reach (hotspot or LAN).
*   **Python**: 3.13+.
*   **Package manager**: `uv` (recommended) or `pip`.

You do **not** need to install `adb` or `scrcpy` yourself — on first use PymordialDroid downloads pinned binaries (scrcpy 4.1, platform-tools 36.0.0) into `~/.pymordialdroid/bin/` and verifies their SHA-256 checksums. System binaries on `PATH` are preferred when present; see [Configuration](configuration.md) for override paths.

## Installation

```bash
git clone https://github.com/magitech-ai/PymordialDroid.git
cd PymordialDroid
uv sync
```

Or as a library dependency:

```bash
uv add pymordialdroid
# or
pip install pymordialdroid
```

## Device preparation

1.  Enable **Developer Options → USB debugging** on the phone.
2.  For wireless fleets: connect over USB once and run `adb tcpip 5555`, or enable **Wireless debugging** (Android 11+) and note the port.
3.  If the device has a lock-screen PIN, have it ready — PymordialDroid can unlock devices (`--pin`, `DEVICE_PIN`, or `~/.pymordialdroid/config.json`; see [Configuration](configuration.md)).

## First steps

Launch the interactive fleet dashboard:

```bash
uv run pymordialdroid
```

Or work from the CLI:

```bash
uv run pymordialdroid list
uv run pymordialdroid add 192.168.137.101 --name "Pixel 8" --pin 1234
uv run pymordialdroid screenshot --device 0 --output-dir ./shots
```

See the [CLI Reference](cli.md) for every subcommand.

## Verify from Python

```python
from pymordialdroid import AndroidApp, AndroidController

app = AndroidApp(app_name="Settings", package_name="com.android.settings")
controller = AndroidController(ip="192.168.137.101", port=5555)
controller.add_app(app)

controller.open_app("Settings", "com.android.settings", timeout=60, wait_time=2)
print(app.is_open(), app.app_state.current_state)
```

More runnable samples live in [`examples/`](https://github.com/magitech-ai/PymordialDroid/tree/main/examples).

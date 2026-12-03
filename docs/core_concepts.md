# Core Concepts

## The Pymordial contract

PymordialDroid implements the [Pymordial](https://github.com/magitech-ai/Pymordial) core abstractions:

*   `AndroidController` extends `PymordialController` — element finding, clicking, OCR, app lifecycle.
*   `AndroidApp` extends `PymordialApp` — the `CLOSED → LOADING → READY` state machine.
*   `AdbDevice`, `AndroidUiDevice`, `TesseractDevice` implement the bridge/vision/OCR blueprints.

## Layered composition

```
FleetCommander ── manages ──> Phone ── wraps ──> AndroidController
                                                   │
            ┌──────────────────┬───────────────────┼──────────────────┐
            ▼                  ▼                   ▼                  ▼
       AdbDevice          AndroidUiDevice     TesseractDevice      ScrcpyDevice
     (bridge/touch)      (vision/elements)      (OCR)          (windows/recording)
```

*   **`Phone`** (async): one physical device — connect/disconnect, shell, taps with
    Gaussian jitter, recording, streaming, unlock. Rebuilds its controller when the
    device's TCP port changes (auto-heal).
*   **`FleetCommander`**: inventory persistence (`fleet_inventory.json`), heartbeat
    monitoring, viewer lifecycle, and fleet-wide batch operations (`fleet_*` methods).
*   **`FleetTUI`**: the Rich dashboard over the commander (Windows keyboard input).

## Touch backends

Input injection picks a backend per capability, with graceful fallback:

1.  **`TouchInjector`** — `sendevent` against the discovered multi-touch input
    device (Linux touch protocol: slots, tracking ids, `BTN_TOUCH`). Needs root
    or a permissive `/dev/input`. Supports multi-pointer, pinch-zoom, rotation.
2.  **`MotionEventInjector`** — `input motionevent` per event. No root; single
    pointer.
3.  **`ScrcpyControlInjector`** — scrcpy-server control socket
    (`INJECT_TOUCH_EVENT`). No root; multi-pointer. AdbDevice starts the server
    daemon lazily (`ScrcpyControlClient.start()`).

The active backend is reachable via `controller.touch_available` and the
`touch_down/touch_move/touch_up/touch_hold/held_touch/precise_drag` surface;
`held_touch` is a context manager for press-and-hold.

## Streaming

Three screen-data paths, for different jobs:

*   **`capture_screen()`** — one-shot `screencap`. Simplest, slowest (~0.5–1s).
*   **`ScrcpyLiveStream`** — a raw H.264 feed from the scrcpy server decoded
    in-process via PyAV: `start_live_stream()` / `get_latest_frame()` /
    `get_live_stats()` (`LiveStreamStats`: fps, staleness, dimensions). This is
    the low-latency path used by `start_headless_feed`.
*   **Recording** — `start_recording`/`stop_recording` produce video files
    (`screenrecord`-based), with `record_evidence` as the fleet-wide convenience.

## Plugins

PymordialDroid publishes four entry points under the `pymordial.plugins` group —
`adb`, `ui`, `scrcpy`, `ocr` — so a Pymordial controller (e.g. PymordialBlue's)
can resolve these implementations through `PluginRegistry.load_from_entry_points()`.
The plugin protocol (`name`, `version`, `initialize(config)`, `shutdown()`) comes
from the core.

# PymordialDroid

**Android Device Fleet Automation**

PymordialDroid is the Android implementation of the [Pymordial](https://github.com/magitech-ai/Pymordial) automation framework. It drives **physical Android devices** — over USB or wireless ADB — as a coordinated fleet: discovery, app lifecycle, touch input, OCR, screen streaming and recording, with an interactive fleet dashboard.

## Highlights

*   **Fleet operations**: register devices by IP/serial/name, batch-launch viewers, record evidence fleet-wide, monitor heartbeats — from the CLI or the Rich TUI.
*   **Full Pymordial contract**: `AndroidController` implements the `PymordialController` ABC (element finding, clicking, OCR), `AndroidApp` the app lifecycle, and the device classes implement the `PymordialBridgeDevice`/`PymordialVisionDevice`/`PymordialOCRDevice` blueprints.
*   **Three touch backends** with automatic fallback: `sendevent` injection (rooted/permissive), `input motionevent` (no root, single pointer), and scrcpy-server control-socket injection (no root, multi-pointer).
*   **Low-latency streaming**: direct scrcpy-server H.264 decoding via PyAV for sub-second frames, plus ghost-mode viewers and virtual displays.
*   **First-run provisioning**: adb/scrcpy binaries are downloaded and SHA-256-verified into `~/.pymordialdroid/bin/` automatically.

## Ecosystem

```
               ┌────────────────────────┐
               │       Pymordial        │
               │ (Abstract Base Classes)│
               └───────────┬────────────┘
                           │
             ┌─────────────┴─────────────┐
             ▼                           ▼
  ┌──────────────────────┐    ┌──────────────────────┐
  │   PymordialDroid     │    │    PymordialBlue     │
  │  (Physical Android,  │    │ (BlueStacks Windows  │
  │  wireless ADB fleets)│    │  Emulator Automation)│
  └──────────────────────┘    └──────────────────────┘
```

## Next Steps

*   [**Getting Started**](getting_started.md): prerequisites, install, first connection.
*   [**CLI Reference**](cli.md): every `pymordialdroid` subcommand.
*   [**Configuration**](configuration.md): `~/.pymordialdroid/`, env vars, binary resolution.
*   [**Core Concepts**](core_concepts.md): controllers, devices, touch backends, streaming, plugins.

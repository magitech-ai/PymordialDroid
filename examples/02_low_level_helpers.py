"""Pure-function helpers you can exercise without a device: scrcpy control
packets, server argv construction, battery parsing, and bit-rate parsing.

    python examples/02_low_level_helpers.py
"""

from pymordialdroid import parse_battery_level, parse_bit_rate
from pymordialdroid.devices.scrcpy_control import (
    ACTION_DOWN,
    ACTION_MOVE,
    ACTION_UP,
    build_touch_packet,
    validate_scid,
)
from pymordialdroid.live_stream import build_server_argv, find_server_blob

# 1. scrcpy control-socket touch injection (INJECT_TOUCH_EVENT packets).
scid = validate_scid(42)  # 31-bit session id, raises ValueError otherwise
down = build_touch_packet(
    ACTION_DOWN, pointer_id=0, x=540.0, y=960.0, width=1080, height=1920
)
move = build_touch_packet(
    ACTION_MOVE, pointer_id=0, x=560.0, y=980.0, width=1080, height=1920
)
up = build_touch_packet(
    ACTION_UP, pointer_id=0, x=560.0, y=980.0, width=1080, height=1920
)
print(f"packet sizes: down={len(down)}B move={len(move)}B up={len(up)}B")

# 2. Build the exact argv for pushing/starting the scrcpy server on a device.
#    build_server_argv takes the bit rate as an int; parse_bit_rate accepts
#    the "2M"-style shorthand.
argv = build_server_argv(
    "adb",
    "192.168.137.101:5555",
    "4.1",
    scid,
    max_size=960,
    bit_rate=parse_bit_rate("2M"),
)
print("argv sample:", argv[:6], "...")

# 3. Locate the scrcpy server jar next to the scrcpy binary.
blob = find_server_blob("scrcpy")
print("server blob:", blob or "not on PATH")

# 4. Parsing helpers.
print("battery:", parse_battery_level("Current Battery Service state:\n  level: 87\n"))
print(
    "bit-rate '2M' ->", parse_bit_rate("2M"), "| '1500000' ->", parse_bit_rate(1500000)
)

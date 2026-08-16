"""Wire format and data model for Openplanet -> local Python telemetry."""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass


# Openplanet's MemoryBuffer writes native little-endian float32 values on Windows.
TELEMETRY_STRUCT = struct.Struct("<16f")
TELEMETRY_SIZE = TELEMETRY_STRUCT.size

FIELD_NAMES = (
    "speed",
    "velocity_x",
    "velocity_y",
    "velocity_z",
    "position_x",
    "position_y",
    "position_z",
    "yaw",
    "pitch",
    "roll",
    "race_time",
    "checkpoint_index",
    "finished",
    "is_running",
    "reserved_0",
    "reserved_1",
)


@dataclass(frozen=True)
class Telemetry:
    speed: float
    velocity_x: float
    velocity_y: float
    velocity_z: float
    position_x: float
    position_y: float
    position_z: float
    yaw: float
    pitch: float
    roll: float
    race_time: float
    checkpoint_index: float
    finished: bool
    is_running: bool
    reserved_0: float = 0.0
    reserved_1: float = 0.0

    def to_observation(self) -> tuple[float, ...]:
        """Return the exact 16-float observation expected by the Mac server."""
        return (
            self.speed,
            self.velocity_x,
            self.velocity_y,
            self.velocity_z,
            self.position_x,
            self.position_y,
            self.position_z,
            self.yaw,
            self.pitch,
            self.roll,
            self.race_time,
            self.checkpoint_index,
            float(self.finished),
            float(self.is_running),
            self.reserved_0,
            self.reserved_1,
        )


def decode_telemetry(packet: bytes) -> Telemetry:
    if len(packet) != TELEMETRY_SIZE:
        raise ValueError(
            f"telemetry packet must be {TELEMETRY_SIZE} bytes; received {len(packet)}"
        )
    values = TELEMETRY_STRUCT.unpack(packet)
    # NaN is intentionally permitted only for roll: the stable script-player API
    # does not expose vehicle roll. All other non-finite values are malformed.
    for index, value in enumerate(values):
        if index != 9 and not math.isfinite(value):
            raise ValueError(f"non-finite telemetry field: {FIELD_NAMES[index]}")
    for index in (12, 13):
        if values[index] not in (0.0, 1.0):
            raise ValueError(f"{FIELD_NAMES[index]} must be encoded as 0.0 or 1.0")
    return Telemetry(*values[:12], bool(values[12]), bool(values[13]), *values[14:])

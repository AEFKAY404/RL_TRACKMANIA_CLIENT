"""Binary protocol shared by the Windows benchmark and the Mac RL server."""

from __future__ import annotations

import socket
import struct
from collections.abc import Sequence


OBSERVATION_FLOATS = 16
ACTION_FLOATS = 3

# ``!`` selects network byte order (big endian) with standard float sizes.
OBSERVATION_STRUCT = struct.Struct("!16f")
ACTION_STRUCT = struct.Struct("!3f")

OBSERVATION_SIZE = OBSERVATION_STRUCT.size
ACTION_SIZE = ACTION_STRUCT.size


def encode_observation(values: Sequence[float]) -> bytes:
    """Encode exactly 16 numeric observation values as network-order float32."""
    if len(values) != OBSERVATION_FLOATS:
        raise ValueError(
            f"observation must contain exactly {OBSERVATION_FLOATS} floats; "
            f"received {len(values)}"
        )
    try:
        packet = OBSERVATION_STRUCT.pack(*values)
    except (struct.error, TypeError, OverflowError) as exc:
        raise ValueError(f"observation contains an invalid float value: {exc}") from exc
    if len(packet) != OBSERVATION_SIZE:  # Defensive invariant check.
        raise RuntimeError("encoded observation has an unexpected packet size")
    return packet


def decode_observation(packet: bytes) -> tuple[float, ...]:
    """Decode one complete observation packet."""
    if len(packet) != OBSERVATION_SIZE:
        raise ValueError(
            f"observation packet must be {OBSERVATION_SIZE} bytes; "
            f"received {len(packet)}"
        )
    return OBSERVATION_STRUCT.unpack(packet)


def encode_action(steering: float, throttle: float, brake: float) -> bytes:
    """Encode an action as three network-order float32 values."""
    try:
        packet = ACTION_STRUCT.pack(steering, throttle, brake)
    except (struct.error, TypeError, OverflowError) as exc:
        raise ValueError(f"action contains an invalid float value: {exc}") from exc
    if len(packet) != ACTION_SIZE:
        raise RuntimeError("encoded action has an unexpected packet size")
    return packet


def decode_action(packet: bytes) -> tuple[float, float, float]:
    """Decode one complete action packet, rejecting wrong-sized input."""
    if len(packet) != ACTION_SIZE:
        raise ValueError(
            f"action packet must be {ACTION_SIZE} bytes; received {len(packet)}"
        )
    return ACTION_STRUCT.unpack(packet)


def recv_exact(sock: socket.socket, byte_count: int) -> bytes:
    """Receive exactly byte_count bytes or raise if the TCP stream closes."""
    if byte_count < 0:
        raise ValueError("byte_count cannot be negative")

    data = bytearray(byte_count)
    view = memoryview(data)
    received = 0
    while received < byte_count:
        count = sock.recv_into(view[received:], byte_count - received)
        if count == 0:
            raise ConnectionError(
                "peer closed the connection while receiving a packet "
                f"({received}/{byte_count} bytes received)"
            )
        received += count
    return bytes(data)

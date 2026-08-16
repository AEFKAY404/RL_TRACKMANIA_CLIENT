"""Versioned observation, command, and episode-status TCP framing."""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass

from protocol import recv_exact


FRAME_MAGIC = b"TMRL"
COMMAND_MAGIC = b"TMCM"
STATUS_MAGIC = b"TMST"
VERSION_1 = 1
VERSION_2 = 2
VERSION_3 = 3
VERSION = VERSION_1  # Legacy compatibility name.
ENCODING_RAW = 0
ENCODING_JPEG = 1
COMMAND_ACTION = 1
COMMAND_RESET_EPISODE = 2
STATUS_RESET_ACCEPTED = 1
STATUS_RACE_READY = 2
STATUS_ENV_PAUSED = 3
STATUS_ENV_RECOVERING = 4
MAX_PAYLOAD_SIZE = 16 * 1024 * 1024

# V1 is retained byte-for-byte. V2 adds explicit uint32 episode ID and step.
FRAME_HEADER_V1 = struct.Struct("!4sBBHQQHHBBI")
FRAME_HEADER_V2 = struct.Struct("!4sBBHQQIIHHBBI")
FRAME_HEADER = FRAME_HEADER_V1
FRAME_HEADER_SIZE = FRAME_HEADER_V1.size
FRAME_HEADER_V2_SIZE = FRAME_HEADER_V2.size

ACTION_STRUCT = struct.Struct("!3f")
ACTION_SIZE = ACTION_STRUCT.size
ACTION_COMMAND_PAYLOAD = struct.Struct("!II3f")
COMMAND_HEADER = struct.Struct("!4sBBH")
COMMAND_HEADER_SIZE = COMMAND_HEADER.size
ACTION_COMMAND_SIZE = COMMAND_HEADER_SIZE + ACTION_COMMAND_PAYLOAD.size
RESET_COMMAND_SIZE = COMMAND_HEADER_SIZE
STATUS_STRUCT = struct.Struct("!4sBBHII")
STATUS_SIZE = STATUS_STRUCT.size


@dataclass(frozen=True)
class FrameHeader:
    frame_id: int
    timestamp_ns: int
    width: int
    height: int
    channels: int
    encoding: int
    payload_length: int
    version: int = VERSION_1
    episode_id: int | None = None
    episode_step: int | None = None


@dataclass(frozen=True)
class Command:
    message_type: int
    action: tuple[float, float, float] | None = None
    episode_id: int | None = None
    episode_step: int | None = None


def _validate_frame_fields(width, height, channels, encoding, payload_length):
    if not 1 <= width <= 65535 or not 1 <= height <= 65535:
        raise ValueError("frame dimensions are outside the uint16 range")
    if channels not in (1, 3) or encoding not in (ENCODING_RAW, ENCODING_JPEG):
        raise ValueError("unsupported frame encoding or channel count")
    if not 0 < payload_length <= MAX_PAYLOAD_SIZE:
        raise ValueError("invalid frame payload length")
    if encoding == ENCODING_RAW and payload_length != width * height * channels:
        raise ValueError("raw payload size does not match frame dimensions")


def encode_frame_message(
    frame_id, timestamp_ns, width, height, channels, encoding, payload,
    protocol_version=VERSION_1, episode_id=None, episode_step=None,
) -> bytes:
    if frame_id < 0 or timestamp_ns < 0:
        raise ValueError("frame id and timestamp cannot be negative")
    _validate_frame_fields(width, height, channels, encoding, len(payload))
    if protocol_version == VERSION_1:
        header = FRAME_HEADER_V1.pack(
            FRAME_MAGIC, VERSION_1, encoding, FRAME_HEADER_V1.size, frame_id,
            timestamp_ns, width, height, channels, 0, len(payload),
        )
    elif protocol_version in (VERSION_2, VERSION_3):
        if episode_id is None or episode_step is None:
            raise ValueError("protocol v2 requires episode_id and episode_step")
        if not 0 <= episode_id <= 0xFFFFFFFF or not 0 <= episode_step <= 0xFFFFFFFF:
            raise ValueError("episode metadata is outside the uint32 range")
        header = FRAME_HEADER_V2.pack(
            FRAME_MAGIC, protocol_version, encoding, FRAME_HEADER_V2.size, frame_id,
            timestamp_ns, episode_id, episode_step, width, height, channels, 0,
            len(payload),
        )
    else:
        raise ValueError(f"unsupported frame protocol version: {protocol_version}")
    return header + payload


def decode_frame_header(packet: bytes) -> FrameHeader:
    if len(packet) not in (FRAME_HEADER_V1.size, FRAME_HEADER_V2.size):
        raise ValueError("invalid frame header size")
    magic, version, encoding, declared_size = struct.unpack("!4sBBH", packet[:8])
    if magic != FRAME_MAGIC or declared_size != len(packet):
        raise ValueError("invalid frame protocol header")
    if version == VERSION_1 and len(packet) == FRAME_HEADER_V1.size:
        _, _, encoding, _, frame_id, timestamp_ns, width, height, channels, reserved, length = FRAME_HEADER_V1.unpack(packet)
        episode_id = episode_step = None
    elif version in (VERSION_2, VERSION_3) and len(packet) == FRAME_HEADER_V2.size:
        _, _, encoding, _, frame_id, timestamp_ns, episode_id, episode_step, width, height, channels, reserved, length = FRAME_HEADER_V2.unpack(packet)
    else:
        raise ValueError("frame version does not match header size")
    _validate_frame_fields(width, height, channels, encoding, length)
    if reserved != 0:
        raise ValueError("frame reserved field must be zero")
    return FrameHeader(frame_id, timestamp_ns, width, height, channels, encoding, length, version, episode_id, episode_step)


def recv_frame(sock) -> tuple[FrameHeader, bytes]:
    prefix = recv_exact(sock, 8)
    magic, version, _, size = struct.unpack("!4sBBH", prefix)
    if magic != FRAME_MAGIC or version not in (VERSION_1, VERSION_2, VERSION_3):
        raise ValueError("invalid frame prefix")
    expected = FRAME_HEADER_V1.size if version == VERSION_1 else FRAME_HEADER_V2.size
    if size != expected:
        raise ValueError("invalid frame header size")
    header = decode_frame_header(prefix + recv_exact(sock, size - 8))
    return header, recv_exact(sock, header.payload_length)


def decode_action(packet: bytes) -> tuple[float, float, float]:
    if len(packet) != ACTION_SIZE:
        raise ValueError(f"action packet must be {ACTION_SIZE} bytes")
    values = ACTION_STRUCT.unpack(packet)
    if not all(math.isfinite(value) for value in values):
        raise ValueError("action values must be finite")
    return (min(1.0, max(-1.0, values[0])), min(1.0, max(0.0, values[1])), min(1.0, max(0.0, values[2])))


def encode_action(steering: float, throttle: float, brake: float) -> bytes:
    if not all(math.isfinite(value) for value in (steering, throttle, brake)):
        raise ValueError("action values must be finite")
    return ACTION_STRUCT.pack(steering, throttle, brake)


def encode_action_command(episode_id: int, episode_step: int, steering: float, throttle: float, brake: float, protocol_version: int = VERSION_2) -> bytes:
    if not 0 <= episode_id <= 0xFFFFFFFF or not 0 <= episode_step <= 0xFFFFFFFF:
        raise ValueError("action episode metadata is outside the uint32 range")
    values = decode_action(encode_action(steering, throttle, brake))
    payload = ACTION_COMMAND_PAYLOAD.pack(episode_id, episode_step, *values)
    if protocol_version not in (VERSION_2, VERSION_3):
        raise ValueError("action commands require protocol v2 or v3")
    return COMMAND_HEADER.pack(COMMAND_MAGIC, protocol_version, COMMAND_ACTION, len(payload)) + payload


def encode_reset_command(protocol_version: int = VERSION_2) -> bytes:
    if protocol_version not in (VERSION_2, VERSION_3):
        raise ValueError("reset commands require protocol v2 or v3")
    return COMMAND_HEADER.pack(COMMAND_MAGIC, protocol_version, COMMAND_RESET_EPISODE, 0)


def decode_command(packet: bytes) -> Command:
    if len(packet) < COMMAND_HEADER_SIZE:
        raise ValueError("command is smaller than its header")
    magic, version, message_type, payload_size = COMMAND_HEADER.unpack(packet[:COMMAND_HEADER_SIZE])
    if magic != COMMAND_MAGIC or version not in (VERSION_2, VERSION_3):
        raise ValueError("invalid command magic or protocol version")
    if len(packet) != COMMAND_HEADER_SIZE + payload_size:
        raise ValueError("command payload size does not match header")
    payload = packet[COMMAND_HEADER_SIZE:]
    if message_type == COMMAND_ACTION and payload_size == ACTION_COMMAND_PAYLOAD.size:
        episode_id, episode_step, steering, throttle, brake = ACTION_COMMAND_PAYLOAD.unpack(payload)
        action = decode_action(ACTION_STRUCT.pack(steering, throttle, brake))
        return Command(message_type, action, episode_id, episode_step)
    if message_type == COMMAND_RESET_EPISODE and payload_size == 0:
        return Command(message_type)
    if message_type not in (COMMAND_ACTION, COMMAND_RESET_EPISODE):
        raise ValueError(f"unknown command type: {message_type}")
    raise ValueError("malformed command payload size")


def recv_command(sock) -> Command:
    header = recv_exact(sock, COMMAND_HEADER_SIZE)
    magic, version, message_type, payload_size = COMMAND_HEADER.unpack(header)
    if magic != COMMAND_MAGIC or version not in (VERSION_2, VERSION_3):
        raise ValueError("invalid command magic or protocol version")
    if payload_size > ACTION_COMMAND_PAYLOAD.size:
        raise ValueError("command payload is too large")
    return decode_command(header + recv_exact(sock, payload_size))


def encode_status(message_type: int, episode_id: int, episode_step: int = 0, protocol_version: int = VERSION_2) -> bytes:
    allowed = (STATUS_RESET_ACCEPTED, STATUS_RACE_READY)
    if protocol_version == VERSION_3:
        allowed += (STATUS_ENV_PAUSED, STATUS_ENV_RECOVERING)
    elif protocol_version != VERSION_2:
        raise ValueError("statuses require protocol v2 or v3")
    if message_type not in allowed:
        raise ValueError("unknown episode status type")
    if not 0 <= episode_id <= 0xFFFFFFFF or not 0 <= episode_step <= 0xFFFFFFFF:
        raise ValueError("episode status metadata is outside the uint32 range")
    return STATUS_STRUCT.pack(STATUS_MAGIC, protocol_version, message_type, STATUS_SIZE, episode_id, episode_step)


def decode_status(packet: bytes) -> tuple[int, int, int]:
    if len(packet) != STATUS_SIZE:
        raise ValueError(f"status must be {STATUS_SIZE} bytes")
    magic, version, message_type, size, episode_id, episode_step = STATUS_STRUCT.unpack(packet)
    if magic != STATUS_MAGIC or version not in (VERSION_2, VERSION_3) or size != STATUS_SIZE:
        raise ValueError("invalid episode status")
    allowed = (STATUS_RESET_ACCEPTED, STATUS_RACE_READY)
    if version == VERSION_3:
        allowed += (STATUS_ENV_PAUSED, STATUS_ENV_RECOVERING)
    if message_type not in allowed:
        raise ValueError("unknown episode status type")
    return message_type, episode_id, episode_step

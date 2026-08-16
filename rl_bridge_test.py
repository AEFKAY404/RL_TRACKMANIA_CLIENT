"""Mac-side protocol-v2 server for manual Trackmania reset validation."""

from __future__ import annotations

import argparse
import socket
import struct

from protocol import recv_exact
from vision_protocol import (
    FRAME_HEADER_V2_SIZE,
    FRAME_MAGIC,
    STATUS_MAGIC,
    STATUS_RACE_READY,
    STATUS_RESET_ACCEPTED,
    STATUS_SIZE,
    decode_frame_header,
    decode_status,
    encode_action_command,
    encode_reset_command,
)


def receive_windows_message(sock):
    magic = recv_exact(sock, 4)
    if magic == STATUS_MAGIC:
        return "status", decode_status(magic + recv_exact(sock, STATUS_SIZE - 4))
    if magic == FRAME_MAGIC:
        prefix = magic + recv_exact(sock, 4)
        _, version, _, header_size = struct.unpack("!4sBBH", prefix)
        if version != 2 or header_size != FRAME_HEADER_V2_SIZE:
            raise ValueError("reset test requires a protocol-v2 observation")
        header = decode_frame_header(prefix + recv_exact(sock, header_size - 8))
        recv_exact(sock, header.payload_length)
        return "frame", header
    raise ValueError(f"unknown Windows message magic: {magic!r}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Fixed-action protocol-v2 reset server")
    parser.add_argument("--bind", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=6000)
    parser.add_argument("--steps-before-reset", type=int, default=100)
    parser.add_argument("--steps-after-reset", type=int, default=100)
    parser.add_argument("--reset-count", type=int, default=2)
    parser.add_argument("--steering", type=float, default=0.0)
    parser.add_argument("--throttle", type=float, default=1.0)
    parser.add_argument("--brake", type=float, default=0.0)
    args = parser.parse_args()
    if args.steps_before_reset < 1 or args.steps_after_reset < 1 or args.reset_count < 1:
        parser.error("step counts and reset count must be positive")

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((args.bind, args.port))
        server.listen(1)
        print(f"Listening on {args.bind}:{args.port}")
        conn, address = server.accept()
        with conn:
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            print(f"Windows connected from {address[0]}:{address[1]}")
            phase = "driving"
            actions_this_episode = 0
            completed_resets = 0
            expected_episode = None
            while True:
                kind, message = receive_windows_message(conn)
                if kind == "status":
                    status_type, episode_id, step = message
                    name = "RESET_ACCEPTED" if status_type == STATUS_RESET_ACCEPTED else "RACE_READY"
                    print(f"{name}: episode_id={episode_id}, episode_step={step}")
                    if status_type == STATUS_RESET_ACCEPTED:
                        expected_episode = episode_id
                        phase = "resetting"
                    elif phase == "resetting":
                        if episode_id != expected_episode or step != 0:
                            raise RuntimeError("RACE_READY episode metadata mismatch")
                        completed_resets += 1
                        actions_this_episode = 0
                        phase = "driving"
                    continue

                header = message
                final_episode = completed_resets >= args.reset_count
                target_steps = args.steps_after_reset if final_episode else args.steps_before_reset
                if phase == "driving" and actions_this_episode >= target_steps and not final_episode:
                    print(f"Requesting RESET_EPISODE after {actions_this_episode} actions")
                    conn.sendall(encode_reset_command())
                    phase = "awaiting_acceptance"
                elif phase == "driving":
                    if header.episode_step != actions_this_episode:
                        raise RuntimeError("episode step sequence mismatch")
                    conn.sendall(encode_action_command(
                        header.episode_id, header.episode_step,
                        args.steering, args.throttle, args.brake,
                    ))
                    actions_this_episode += 1
                    if final_episode and actions_this_episode >= target_steps:
                        print(f"Reset integration sequence complete ({completed_resets} resets)")
                        return 0
                else:
                    raise RuntimeError(f"observation arrived while reset state was {phase}")


if __name__ == "__main__":
    raise SystemExit(main())

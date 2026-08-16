"""Trackmania vision -> Mac action -> virtual gamepad loop."""

from __future__ import annotations

import argparse
import math
import select
import socket
import statistics
import sys
import time
from dataclasses import dataclass, field

from episode import RaceStartStateMachine
from game_supervisor import GameSupervisor
from ui_detection.detector import TemplateDetector
from vision.capture import CaptureError, TrackmaniaCapture, parse_rect
from vision.preprocess import encode_jpeg, preprocess_frame
from vision_protocol import (
    ACTION_SIZE,
    ACTION_COMMAND_PAYLOAD,
    COMMAND_ACTION,
    COMMAND_HEADER,
    COMMAND_HEADER_SIZE,
    COMMAND_MAGIC,
    COMMAND_RESET_EPISODE,
    ENCODING_JPEG,
    ENCODING_RAW,
    STATUS_RACE_READY,
    STATUS_RESET_ACCEPTED,
    VERSION_1,
    VERSION_2,
    VERSION_3,
    decode_action,
    decode_command,
    encode_status,
    encode_frame_message,
)
from window_focus import focus_trackmania


@dataclass
class VisionStats:
    frames_sent: int = 0
    actions_received: int = 0
    failures: int = 0
    late_frames: int = 0
    dropped_frames: int = 0
    capture_ms: list[float] = field(default_factory=list)
    rtt_ms: list[float] = field(default_factory=list)
    loop_starts_ns: list[int] = field(default_factory=list)
    trainer_pause_count: int = 0
    total_trainer_pause_seconds: float = 0.0
    longest_trainer_pause_seconds: float = 0.0
    control_neutralization_count: int = 0
    ui_interruptions_total: int = 0
    ui_interruptions_press_a: int = 0
    ui_interruptions_post_run_menu: int = 0
    ui_interruptions_race_finished: int = 0

    def record_ui_interruption(self, state) -> None:
        self.ui_interruptions_total += 1
        if state.name == "PRESS_A_TO_START":
            self.ui_interruptions_press_a += 1
        elif state.name == "POST_RUN_MENU":
            self.ui_interruptions_post_run_menu += 1
        elif state.name == "RACE_FINISHED":
            self.ui_interruptions_race_finished += 1


class NeutralController:
    """Explicit no-control mode for safe transport benchmarking."""

    def apply(self, steering: float, throttle: float, brake: float) -> None:
        del steering, throttle, brake

    def reset(self) -> None:
        pass

    def press_confirm(self, hold_seconds: float = 0.2) -> None:
        del hold_seconds

    def give_up(self, hold_seconds: float = 0.2) -> None:
        del hold_seconds

    def close(self) -> None:
        pass


def positive_float(value: str) -> float:
    parsed = float(value)
    if not math.isfinite(parsed) or parsed <= 0:
        raise argparse.ArgumentTypeError("must be a positive finite number")
    return parsed


def positive_int(value: str) -> int:
    parsed = int(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return parsed


def valid_port(value: str) -> int:
    parsed = int(value)
    if not 1 <= parsed <= 65535:
        raise argparse.ArgumentTypeError("must be between 1 and 65535")
    return parsed


def percentile(values: list[float], percent: float) -> float:
    ordered = sorted(values)
    position = (len(ordered) - 1) * percent / 100.0
    low = math.floor(position)
    high = math.ceil(position)
    return ordered[low] if low == high else ordered[low] + (position - low) * (ordered[high] - ordered[low])


def connect(host: str, port: int, timeout: float) -> socket.socket:
    sock = socket.create_connection((host, port), timeout=timeout)
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    sock.settimeout(timeout)
    return sock


def close_socket(sock: socket.socket | None) -> None:
    if sock is None:
        return
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    sock.close()


def neutralize_and_close(controller, sock: socket.socket | None) -> None:
    """Fail closed on a broken command stream before discarding its framing."""
    controller.reset()
    close_socket(sock)


def perform_reset_handshake(sock, controller, episode, protocol_version=VERSION_2) -> None:
    """Acknowledge reset, run it fail-closed, then announce the ready episode."""
    print("RESET_EPISODE received")
    controller.reset()
    print("Controls neutralized")
    next_episode_id = episode.episode_id + 1
    sock.sendall(encode_status(STATUS_RESET_ACCEPTED, next_episode_id, 0, protocol_version))
    episode.reset_and_start_episode()
    sock.sendall(encode_status(STATUS_RACE_READY, episode.episode_id, 0, protocol_version))
    print(f"RACE_READY: episode_id={episode.episode_id}, episode_step=0")
    print(f"RL episode started: episode_id={episode.episode_id}, episode_step=0")


def wait_for_trainer_command(
    sock,
    protocol_version: int,
    controller,
    stats: VisionStats,
    control_safety_timeout: float,
    training_pause_timeout: float,
    clock=time.monotonic,
    select_fn=select.select,
    log=print,
):
    """Read one response while neutralizing safely during bounded trainer pauses."""
    if not 0 < control_safety_timeout < training_pause_timeout:
        raise ValueError("control safety timeout must be below training pause timeout")
    started = clock()
    safety_deadline = started + control_safety_timeout
    failure_deadline = started + training_pause_timeout
    neutralized = False
    packet = bytearray()
    expected_size = ACTION_SIZE if protocol_version == VERSION_1 else COMMAND_HEADER_SIZE

    while len(packet) < expected_size:
        now = clock()
        if not neutralized and now >= safety_deadline:
            controller.reset()
            neutralized = True
            stats.control_neutralization_count += 1
            log(
                f"ACTION delayed {now - started:.3f} s; controls neutralized "
                "while waiting for trainer"
            )
        if now >= failure_deadline:
            raise TimeoutError(
                f"trainer did not respond within {training_pause_timeout:g} seconds"
            )
        next_deadline = failure_deadline if neutralized else min(safety_deadline, failure_deadline)
        readable, _, _ = select_fn([sock], [], [], max(0.0, next_deadline - now))
        if not readable:
            continue
        chunk = sock.recv(expected_size - len(packet))
        if not chunk:
            raise ConnectionError("peer closed while Windows was waiting for a command")
        packet.extend(chunk)
        if protocol_version in (VERSION_2, VERSION_3) and len(packet) == COMMAND_HEADER_SIZE:
            magic, version, _, payload_size = COMMAND_HEADER.unpack(packet)
            if magic != COMMAND_MAGIC or version != protocol_version:
                raise ValueError("invalid command magic or protocol version")
            if payload_size > ACTION_COMMAND_PAYLOAD.size:
                raise ValueError("command payload is too large")
            expected_size = COMMAND_HEADER_SIZE + payload_size

    waited = clock() - started
    if neutralized:
        stats.trainer_pause_count += 1
        stats.total_trainer_pause_seconds += waited
        stats.longest_trainer_pause_seconds = max(stats.longest_trainer_pause_seconds, waited)
        log(f"Trainer resumed after {waited:.3f} s")
    if protocol_version == VERSION_1:
        return COMMAND_ACTION, decode_action(bytes(packet)), None, None
    command = decode_command(bytes(packet))
    return command.message_type, command.action, command.episode_id, command.episode_step


def print_stats(stats: VisionStats, elapsed_seconds: float) -> None:
    print("\n========== VISION LOOP STATISTICS ==========")
    print(f"Frames sent: {stats.frames_sent}")
    print(f"Actions received: {stats.actions_received}")
    print(f"Failures: {stats.failures}")
    print(f"Late frames: {stats.late_frames}")
    print(f"Dropped schedule slots: {stats.dropped_frames}")
    print(f"Trainer pauses: {stats.trainer_pause_count}")
    print(f"Longest trainer pause: {stats.longest_trainer_pause_seconds:.3f} s")
    print(f"Total trainer pause time: {stats.total_trainer_pause_seconds:.3f} s")
    print(f"Safety neutralizations: {stats.control_neutralization_count}")
    print(f"UI interruptions: {stats.ui_interruptions_total}")
    print(f"  PRESS_A_TO_START: {stats.ui_interruptions_press_a}")
    print(f"  POST_RUN_MENU:    {stats.ui_interruptions_post_run_menu}")
    print(f"  RACE_FINISHED:    {stats.ui_interruptions_race_finished}")
    if stats.capture_ms:
        print(f"Capture latency mean: {statistics.fmean(stats.capture_ms):.3f} ms")
        print(f"Capture latency median: {statistics.median(stats.capture_ms):.3f} ms")
        print(f"Capture latency P95: {percentile(stats.capture_ms, 95):.3f} ms")
    if stats.rtt_ms:
        print(f"Network RTT mean: {statistics.fmean(stats.rtt_ms):.3f} ms")
        print(f"Network RTT median: {statistics.median(stats.rtt_ms):.3f} ms")
        print(f"Network RTT P95: {percentile(stats.rtt_ms, 95):.3f} ms")
    if len(stats.loop_starts_ns) >= 2:
        span = (stats.loop_starts_ns[-1] - stats.loop_starts_ns[0]) / 1e9
        effective_hz = (len(stats.loop_starts_ns) - 1) / span if span > 0 else 0.0
    else:
        effective_hz = stats.frames_sent / elapsed_seconds if elapsed_seconds > 0 else 0.0
    print(f"Effective loop rate: {effective_hz:.3f} Hz")
    print("============================================")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Trackmania vision/action client")
    parser.add_argument("--host", default="192.168.1.12")
    parser.add_argument("--port", type=valid_port, default=6000)
    parser.add_argument("--hz", type=positive_float, default=20.0)
    parser.add_argument("--width", type=positive_int, default=160)
    parser.add_argument("--height", type=positive_int, default=90)
    color = parser.add_mutually_exclusive_group()
    color.add_argument("--grayscale", action="store_true", default=True)
    color.add_argument("--rgb", action="store_true")
    parser.add_argument("--encoding", choices=("raw", "jpeg"), default="raw")
    parser.add_argument("--jpeg-quality", type=int, default=80)
    parser.add_argument("--timeout", type=positive_float, default=2.0)
    parser.add_argument("--control-safety-timeout", type=positive_float, default=0.25)
    parser.add_argument("--training-pause-timeout", type=positive_float, default=30.0)
    parser.add_argument("--reconnect-delay", type=positive_float, default=1.0)
    parser.add_argument("--iterations", type=int, default=0, help="0 runs until Ctrl+C")
    parser.add_argument("--protocol-version", type=int, choices=(1, 2, 3), default=2)
    parser.add_argument("--capture-backend", choices=("window", "dxcam"), default="window")
    parser.add_argument("--process-name", default="Trackmania.exe")
    parser.add_argument("--rect", help="manual left,top,right,bottom screen rectangle")
    parser.add_argument("--output-idx", type=int, default=0)
    parser.add_argument("--no-control", action="store_true", help="receive but do not apply actions")
    parser.add_argument(
        "--auto-start",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="press Xbox A and wait out the countdown (default: enabled)",
    )
    parser.add_argument("--countdown-seconds", type=positive_float, default=2.72)
    parser.add_argument("--gamepad-warmup-seconds", type=positive_float, default=2.0)
    parser.add_argument("--focus-timeout-seconds", type=positive_float, default=5.0)
    parser.add_argument("--focus-settle-ms", type=positive_float, default=300.0)
    parser.add_argument("--confirm-hold-ms", type=positive_float, default=200.0)
    parser.add_argument("--confirm-post-delay-ms", type=positive_float, default=200.0)
    parser.add_argument("--give-up-hold-ms", "--restart-hold-ms", dest="give_up_hold_ms", type=positive_float, default=200.0)
    parser.add_argument("--give-up-post-delay-ms", "--restart-post-delay-ms", dest="give_up_post_delay_ms", type=positive_float, default=200.0)
    parser.add_argument("--ui-supervision", action="store_true", help="enable real-template UI gating (requires protocol v3)")
    parser.add_argument("--ui-template-config", default="ui_detection/templates.json")
    parser.add_argument("--ui-threshold", type=positive_float, default=0.90)
    parser.add_argument("--ui-clear-stability-seconds", type=positive_float, default=0.5)
    parser.add_argument(
        "--ui-manual-recovery-timeout", "--ui-recovery-timeout",
        dest="ui_manual_recovery_timeout", type=positive_float, default=300.0,
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if (args.iterations < 0 or not 1 <= args.jpeg_quality <= 100
            or args.control_safety_timeout >= args.training_pause_timeout):
        print(
            "iterations cannot be negative, JPEG quality must be 1..100, and "
            "control safety timeout must be below training pause timeout",
            file=sys.stderr,
        )
        return 2
    if args.ui_supervision and args.protocol_version != VERSION_3:
        print("--ui-supervision requires --protocol-version 3", file=sys.stderr)
        return 2
    try:
        manual_rect = parse_rect(args.rect) if args.rect else None
    except ValueError as exc:
        print(f"Invalid capture rectangle: {exc}", file=sys.stderr)
        return 2

    controller = None
    capture = None
    sock: socket.socket | None = None
    stats = VisionStats()
    started_ns = time.perf_counter_ns()
    period_ns = round(1e9 / args.hz)
    next_deadline_ns = started_ns
    frame_id = 0
    next_connect_time = 0.0
    capture_problem: str | None = None
    supervisor = None
    try:
        capture = TrackmaniaCapture(
            backend=args.capture_backend,
            process_name=args.process_name,
            manual_rect=manual_rect,
            output_idx=args.output_idx,
            target_fps=max(args.hz, 60.0),
        )
        print(capture.source.describe())
        while sock is None:
            try:
                sock = connect(args.host, args.port, args.timeout)
                print(f"Connected to vision server at {args.host}:{args.port}")
            except OSError as exc:
                stats.failures += 1
                print(f"Vision server unavailable; retrying: {exc}", file=sys.stderr)
                time.sleep(args.reconnect_delay)

        controller = NeutralController() if args.no_control else __import__("control.gamepad", fromlist=["VirtualGamepad"]).VirtualGamepad()
        episode = RaceStartStateMachine(
            controller,
            focus_game=lambda: focus_trackmania(
                capture.source.hwnd,
                capture.source.process_id,
                args.focus_timeout_seconds,
            ),
            gamepad_warmup_seconds=args.gamepad_warmup_seconds,
            focus_settle_seconds=args.focus_settle_ms / 1000.0,
            countdown_seconds=args.countdown_seconds,
            confirm_hold_seconds=args.confirm_hold_ms / 1000.0,
            confirm_post_delay_seconds=args.confirm_post_delay_ms / 1000.0,
            give_up_hold_seconds=args.give_up_hold_ms / 1000.0,
            give_up_post_delay_seconds=args.give_up_post_delay_ms / 1000.0,
        )
        episode.start_episode(auto_confirm=args.auto_start)
        if args.protocol_version in (VERSION_2, VERSION_3):
            sock.sendall(encode_status(STATUS_RACE_READY, episode.episode_id, 0, args.protocol_version))
            print(f"RACE_READY: episode_id={episode.episode_id}, episode_step=0")
        if args.ui_supervision:
            detector = TemplateDetector(args.ui_template_config, args.ui_threshold)
            supervisor = GameSupervisor(
                detector, episode, sock, capture.capture,
                clear_stability_seconds=args.ui_clear_stability_seconds,
                manual_recovery_timeout=args.ui_manual_recovery_timeout,
                on_interruption=stats.record_ui_interruption,
            )
        print(f"RL episode started: episode_id={episode.episode_id}, episode_step=0")
        next_deadline_ns = time.perf_counter_ns()
        while args.iterations == 0 or episode.episode_step < args.iterations:
            if not episode.observations_enabled:
                controller.reset()
                raise RuntimeError("RL observation blocked outside RACE_ACTIVE")
            remaining_ns = next_deadline_ns - time.perf_counter_ns()
            if remaining_ns > 0:
                time.sleep(remaining_ns / 1e9)
            loop_start_ns = time.perf_counter_ns()
            stats.loop_starts_ns.append(loop_start_ns)
            if loop_start_ns > next_deadline_ns + period_ns // 10:
                stats.late_frames += 1

            try:
                capture_start_ns = time.perf_counter_ns()
                captured = capture.capture()
                capture_end_ns = time.perf_counter_ns()
                processed = preprocess_frame(captured, args.width, args.height, not args.rgb)
                stats.capture_ms.append((capture_end_ns - capture_start_ns) / 1e6)
                if capture_problem is not None:
                    print("Trackmania capture restored")
                    capture_problem = None
            except (CaptureError, RuntimeError, ValueError) as exc:
                message = str(exc)
                if message != capture_problem:
                    print(f"Capture unavailable: {message}", file=sys.stderr)
                    capture_problem = message
                stats.failures += 1
                controller.reset()
                next_deadline_ns += period_ns
                now_ns = time.perf_counter_ns()
                if now_ns >= next_deadline_ns + period_ns:
                    missed = (now_ns - next_deadline_ns) // period_ns
                    stats.dropped_frames += missed
                    next_deadline_ns += missed * period_ns
                continue

            if supervisor is not None:
                supervisor.sock = sock
                try:
                    supervised = supervisor.inspect(captured)
                except (OSError, RuntimeError, TimeoutError, ValueError) as exc:
                    stats.failures += 1
                    controller.reset()
                    raise RuntimeError(f"environment recovery failed safely: {exc}") from exc
                if not supervised.allow_observation:
                    next_deadline_ns = time.perf_counter_ns()
                    continue

            channels = processed.shape[2]
            if args.encoding == "jpeg":
                payload = encode_jpeg(processed, args.jpeg_quality)
                encoding = ENCODING_JPEG
            else:
                payload = processed.tobytes(order="C")
                encoding = ENCODING_RAW
            message = encode_frame_message(
                frame_id, capture_end_ns, args.width, args.height, channels, encoding,
                payload, protocol_version=args.protocol_version,
                episode_id=episode.episode_id, episode_step=episode.episode_step,
            )

            if sock is None and time.monotonic() >= next_connect_time:
                try:
                    sock = connect(args.host, args.port, args.timeout)
                    print(f"Connected to vision server at {args.host}:{args.port}")
                    if args.protocol_version in (VERSION_2, VERSION_3):
                        sock.sendall(encode_status(
                            STATUS_RACE_READY, episode.episode_id, episode.episode_step,
                            args.protocol_version,
                        ))
                except OSError as exc:
                    stats.failures += 1
                    controller.reset()
                    next_connect_time = time.monotonic() + args.reconnect_delay
                    print(f"Vision server unavailable: {exc}", file=sys.stderr)

            if sock is not None:
                network_start_ns = time.perf_counter_ns()
                try:
                    sock.sendall(message)
                    stats.frames_sent += 1
                    frame_id += 1
                    command_type, action, action_episode_id, action_episode_step = (
                        wait_for_trainer_command(
                            sock, args.protocol_version, controller, stats,
                            args.control_safety_timeout, args.training_pause_timeout,
                        )
                    )
                    if args.protocol_version in (VERSION_2, VERSION_3):
                        if command_type == COMMAND_ACTION and (
                            action_episode_id != episode.episode_id
                            or action_episode_step != episode.episode_step
                        ):
                            raise ValueError("ACTION episode metadata does not match observation")
                    network_end_ns = time.perf_counter_ns()
                    stats.rtt_ms.append((network_end_ns - network_start_ns) / 1e6)
                    if command_type == COMMAND_RESET_EPISODE:
                        perform_reset_handshake(sock, controller, episode, args.protocol_version)
                        next_deadline_ns = time.perf_counter_ns()
                        continue
                    if action is None:
                        raise ValueError("ACTION command has no payload")
                    stats.actions_received += 1
                    if episode.apply_policy_action(action):
                        episode.complete_step()
                except (OSError, ConnectionError, ValueError) as exc:
                    stats.failures += 1
                    neutralize_and_close(controller, sock)
                    sock = None
                    next_connect_time = time.monotonic() + args.reconnect_delay
                    print(f"Vision connection lost; controls neutral: {exc}", file=sys.stderr)

            next_deadline_ns += period_ns
            now_ns = time.perf_counter_ns()
            if now_ns >= next_deadline_ns + period_ns:
                missed = (now_ns - next_deadline_ns) // period_ns
                stats.dropped_frames += missed
                next_deadline_ns += missed * period_ns
    except KeyboardInterrupt:
        print("\nVision client interrupted.")
    except (CaptureError, RuntimeError, OSError, ValueError) as exc:
        print(f"Startup error: {exc}", file=sys.stderr)
        stats.failures += 1
        return_code = 1
    else:
        return_code = 0
    finally:
        close_socket(sock)
        if controller is not None:
            try:
                controller.reset()
            finally:
                controller.close()
        if capture is not None:
            capture.close()
        elapsed = (time.perf_counter_ns() - started_ns) / 1e9
        print_stats(stats, elapsed)
    return return_code


if __name__ == "__main__":
    raise SystemExit(main())

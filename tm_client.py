"""Windows-to-Mac round-trip latency benchmark for a future Trackmania RL loop."""

from __future__ import annotations

import argparse
import math
import socket
import statistics
import sys
import time
from dataclasses import dataclass
from typing import Callable

from protocol import ACTION_SIZE, decode_action, encode_observation, recv_exact


@dataclass(frozen=True)
class BenchmarkResult:
    requested: int
    attempted: int
    successful: int
    failures: int
    latencies_ms: list[float]
    effective_hz: float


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


def make_fake_observation(step: int, now_ns: int) -> tuple[float, ...]:
    """Produce plausible, deterministic-enough placeholder vehicle telemetry."""
    t = step / 20.0
    speed = 45.0 + 22.0 * math.sin(t * 0.31)
    yaw = (t * 0.18) % (2.0 * math.pi)
    return (
        speed,
        speed * math.cos(yaw),
        0.4 * math.sin(t * 1.7),
        speed * math.sin(yaw),
        120.0 + t * 8.0,
        3.0 + 0.7 * math.sin(t * 0.9),
        -45.0 + t * 4.0,
        yaw,
        0.03 * math.sin(t),
        0.05 * math.cos(t * 0.7),
        (step % 2000) / 2000.0,
        float((step // 200) % 10),
        4500.0 + 1800.0 * math.sin(t * 0.5),
        float(1 + (step // 80) % 5),
        abs(0.08 * math.sin(t * 2.1)),
        float((now_ns // 1_000_000) % 1_000_000),
    )


def percentile(sorted_values: list[float], percent: float) -> float:
    """Linearly interpolate between adjacent order statistics (R-7 method)."""
    if not sorted_values:
        raise ValueError("percentile requires at least one value")
    if not 0.0 <= percent <= 100.0:
        raise ValueError("percent must be between 0 and 100")
    position = (len(sorted_values) - 1) * percent / 100.0
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return sorted_values[lower]
    fraction = position - lower
    return sorted_values[lower] + fraction * (
        sorted_values[upper] - sorted_values[lower]
    )


def sleep_until(deadline_ns: int) -> None:
    """Wait until an absolute perf-counter deadline, tolerating interruptions."""
    while True:
        remaining_ns = deadline_ns - time.perf_counter_ns()
        if remaining_ns <= 0:
            return
        time.sleep(remaining_ns / 1_000_000_000)


def run_benchmark(
    host: str,
    port: int,
    hz: float,
    iterations: int,
    timeout: float,
    observation_provider: Callable[[int, int], tuple[float, ...]] = make_fake_observation,
) -> BenchmarkResult:
    period_ns = round(1_000_000_000 / hz)
    latencies_ms: list[float] = []
    failures = 0
    start_times_ns: list[int] = []

    print(f"Connecting to {host}:{port} (timeout {timeout:g} s)...")
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
    except (TimeoutError, socket.timeout) as exc:
        raise ConnectionError(
            f"connection to {host}:{port} timed out after {timeout:g} seconds"
        ) from exc
    except OSError as exc:
        raise ConnectionError(f"could not connect to {host}:{port}: {exc}") from exc

    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    sock.settimeout(timeout)
    schedule_start_ns = time.perf_counter_ns()

    try:
        for index in range(iterations):
            sleep_until(schedule_start_ns + index * period_ns)
            request_start_ns = time.perf_counter_ns()
            start_times_ns.append(request_start_ns)
            observation = observation_provider(index, request_start_ns)

            try:
                sock.sendall(encode_observation(observation))
                action_packet = recv_exact(sock, ACTION_SIZE)
                decode_action(action_packet)  # Also validates the packet size.
            except (TimeoutError, socket.timeout) as exc:
                failures += 1
                raise ConnectionError(
                    f"response timed out at iteration {index + 1} after "
                    f"{timeout:g} seconds; the stream can no longer be safely reused"
                ) from exc
            except (ConnectionError, OSError, ValueError) as exc:
                failures += 1
                raise ConnectionError(
                    f"network/protocol failure at iteration {index + 1}: {exc}"
                ) from exc

            request_end_ns = time.perf_counter_ns()
            latencies_ms.append((request_end_ns - request_start_ns) / 1_000_000)

            if (index + 1) % 100 == 0 or index + 1 == iterations:
                print(f"Progress: {index + 1}/{iterations}")
    finally:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        sock.close()

    attempted = len(start_times_ns)
    if attempted >= 2:
        elapsed_start_seconds = (start_times_ns[-1] - start_times_ns[0]) / 1e9
        effective_hz = (attempted - 1) / elapsed_start_seconds
    elif attempted == 1 and latencies_ms:
        effective_hz = 1000.0 / latencies_ms[0]
    else:
        effective_hz = 0.0

    return BenchmarkResult(
        requested=iterations,
        attempted=attempted,
        successful=len(latencies_ms),
        failures=failures,
        latencies_ms=latencies_ms,
        effective_hz=effective_hz,
    )


def print_results(result: BenchmarkResult) -> None:
    values = sorted(result.latencies_ms)
    print("\n========== RL NETWORK BENCHMARK ==========\n")
    print(f"Iterations: {result.requested}")
    print(f"Successful: {result.successful}")
    print(f"Failures: {result.failures}")
    print()

    if values:
        print(f"RTT minimum: {values[0]:.3f} ms")
        print(f"RTT average: {statistics.fmean(values):.3f} ms")
        print(f"RTT median: {statistics.median(values):.3f} ms")
        print()
        print(f"P90: {percentile(values, 90):.3f} ms")
        print(f"P95: {percentile(values, 95):.3f} ms")
        print(f"P99: {percentile(values, 99):.3f} ms")
        print()
        print(f"Maximum: {values[-1]:.3f} ms")
        print(f"Standard deviation: {statistics.pstdev(values):.3f} ms")
        print()
        for threshold in (5, 10, 20, 50, 100):
            count = sum(value > threshold for value in values)
            percentage = 100.0 * count / len(values)
            print(
                f"Responses > {threshold} ms: {count} "
                f"({percentage:.2f}%)"
            )
    else:
        print("No successful RTT samples were collected.")

    print()
    print(f"Effective loop frequency: {result.effective_hz:.3f} Hz")
    print("\n==========================================")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Benchmark the Windows -> Mac RL inference round trip."
    )
    parser.add_argument("--host", default="192.168.1.12", help="Mac server host")
    parser.add_argument("--port", type=valid_port, default=5555, help="Mac server port")
    parser.add_argument("--hz", type=positive_float, default=20.0, help="target loop rate")
    parser.add_argument(
        "--iterations", type=positive_int, default=1000, help="number of requests"
    )
    parser.add_argument(
        "--timeout",
        type=positive_float,
        default=2.0,
        help="connection and response timeout in seconds",
    )
    parser.add_argument(
        "--telemetry",
        choices=("fake", "real"),
        default="fake",
        help="observation source (default: fake)",
    )
    parser.add_argument("--telemetry-host", default="127.0.0.1")
    parser.add_argument("--telemetry-port", type=valid_port, default=9000)
    parser.add_argument(
        "--telemetry-timeout",
        type=positive_float,
        default=1.0,
        help="maximum wait and sample age for real telemetry",
    )
    parser.add_argument("--debug", action="store_true", help="verbose telemetry errors")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    result: BenchmarkResult | None = None
    telemetry_receiver = None
    try:
        observation_provider = make_fake_observation
        if args.telemetry == "real":
            from telemetry.receiver import TelemetryReceiver

            telemetry_receiver = TelemetryReceiver(
                args.telemetry_host,
                args.telemetry_port,
                socket_timeout=args.telemetry_timeout,
                debug=args.debug,
            )
            telemetry_receiver.start()
            initial = telemetry_receiver.wait_for_latest(
                timeout=args.telemetry_timeout, max_age=args.telemetry_timeout
            )
            if initial is None:
                raise ConnectionError(
                    "no fresh Openplanet telemetry received; ensure Trackmania, "
                    "Openplanet, and the telemetry plugin are running"
                )

            def real_observation(_: int, __: int) -> tuple[float, ...]:
                telemetry = telemetry_receiver.wait_for_latest(
                    timeout=args.telemetry_timeout, max_age=args.telemetry_timeout
                )
                if telemetry is None:
                    raise ConnectionError(
                        f"telemetry unavailable or stale for "
                        f"{args.telemetry_timeout:g} seconds"
                    )
                return telemetry.to_observation()

            observation_provider = real_observation

        result = run_benchmark(
            args.host,
            args.port,
            args.hz,
            args.iterations,
            args.timeout,
            observation_provider,
        )
    except KeyboardInterrupt:
        print("\nBenchmark interrupted by user.", file=sys.stderr)
        return 130
    except ConnectionError as exc:
        print(f"\nError: {exc}", file=sys.stderr)
        return 1
    finally:
        if telemetry_receiver is not None:
            telemetry_receiver.stop()

    print_results(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

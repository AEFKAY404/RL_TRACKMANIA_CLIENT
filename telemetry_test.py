"""Print locally received Trackmania telemetry at a human-readable rate."""

from __future__ import annotations

import argparse
import math
import time

from telemetry.receiver import TelemetryReceiver


def main() -> int:
    parser = argparse.ArgumentParser(description="Test Openplanet telemetry locally")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9000)
    parser.add_argument("--print-hz", type=float, default=2.0)
    parser.add_argument("--timeout", type=float, default=1.0)
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or args.print_hz <= 0 or args.timeout <= 0:
        parser.error("port must be valid and rates/timeouts must be positive")

    receiver = TelemetryReceiver(
        args.host, args.port, socket_timeout=args.timeout, debug=args.debug
    )
    receiver.start()
    try:
        while True:
            telemetry = receiver.get_latest(max_age=args.timeout)
            if telemetry is None:
                print("Waiting for fresh Openplanet telemetry...")
            else:
                roll = "unavailable" if math.isnan(telemetry.roll) else f"{telemetry.roll:.3f}"
                print(
                    f"\nspeed:        {telemetry.speed:.1f}\n"
                    f"velocity:     [{telemetry.velocity_x:.2f}, "
                    f"{telemetry.velocity_y:.2f}, {telemetry.velocity_z:.2f}]\n"
                    f"position:     [{telemetry.position_x:.2f}, "
                    f"{telemetry.position_y:.2f}, {telemetry.position_z:.2f}]\n"
                    f"orientation:  [yaw={telemetry.yaw:.3f}, "
                    f"pitch={telemetry.pitch:.3f}, roll={roll}]\n"
                    f"race_time:    {telemetry.race_time:.3f}\n"
                    f"checkpoint:   {int(telemetry.checkpoint_index)}\n"
                    f"finished:     {str(telemetry.finished).lower()}\n"
                    f"running:      {str(telemetry.is_running).lower()}\n"
                    f"telemetry rate: {receiver.rate_hz:.1f} Hz"
                )
            time.sleep(1.0 / args.print_hz)
    except KeyboardInterrupt:
        print("\nTelemetry test stopped.")
    finally:
        receiver.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

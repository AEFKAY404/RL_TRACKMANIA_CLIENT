"""Deliberate, low-intensity virtual controller test."""

from __future__ import annotations

import sys
import time
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from control.gamepad import VirtualGamepad


def main() -> int:
    print("WARNING: This will send virtual controller input in 3 seconds.")
    print("Open a safe LOCAL Trackmania map. Do not use this in online competition.")
    print("Press Ctrl+C now to cancel. Controls are neutralized on every exit.")
    try:
        time.sleep(3)
        with VirtualGamepad() as controller:
            steps = (
                ("neutral", 0.0, 0.0, 0.0, 1.0),
                ("throttle", 0.0, 0.35, 0.0, 2.0),
                ("neutral", 0.0, 0.0, 0.0, 1.0),
                ("slight left", -0.25, 0.0, 0.0, 1.0),
                ("neutral", 0.0, 0.0, 0.0, 1.0),
                ("slight right", 0.25, 0.0, 0.0, 1.0),
                ("brief brake", 0.0, 0.0, 0.35, 0.5),
                ("neutral", 0.0, 0.0, 0.0, 1.0),
            )
            for name, steering, throttle, brake, duration in steps:
                print(name)
                controller.apply(steering, throttle, brake)
                time.sleep(duration)
    except KeyboardInterrupt:
        print("\nControl test cancelled; controls neutralized.")
        return 130
    except (RuntimeError, ValueError) as exc:
        print(f"Control error: {exc}", file=sys.stderr)
        return 1
    print("Control test complete; controls neutralized.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

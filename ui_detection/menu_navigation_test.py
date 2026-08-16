"""Standalone, explicit candidate-button test for Trackmania's Restart menu."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from control.gamepad import VirtualGamepad  # noqa: E402
from game_supervisor import MenuNavigator  # noqa: E402
from vision.capture import TrackmaniaCapture  # noqa: E402
from window_focus import focus_trackmania  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Manually validate a Restart-menu candidate action")
    parser.add_argument("--action", required=True, choices=("a", "b"))
    parser.add_argument("--hold-ms", type=float, default=200.0)
    args = parser.parse_args()
    print("Place Trackmania on the Restart/Quit menu. No action is sent for 3 seconds.")
    with TrackmaniaCapture(target_fps=30.0) as capture, VirtualGamepad() as controller:
        controller.reset()
        focus_trackmania(capture.source.hwnd, capture.source.process_id, 5.0)
        time.sleep(3.0)
        MenuNavigator(controller, args.action).select_restart(args.hold_ms / 1000.0)
        print(f"Candidate Xbox {args.action.upper()} sent and released; inspect Trackmania manually.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

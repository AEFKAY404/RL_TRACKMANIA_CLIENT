"""Interactive template-score display; never used by normal training."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ui_detection.detector import TemplateDetector  # noqa: E402
from vision.capture import TrackmaniaCapture  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Debug Trackmania UI templates")
    parser.add_argument("--config", default=str(Path(__file__).with_name("templates.json")))
    parser.add_argument("--threshold", type=float, default=0.90)
    args = parser.parse_args()
    detector = TemplateDetector(args.config, args.threshold)
    with TrackmaniaCapture(target_fps=30.0) as capture:
        while True:
            frame = capture.capture()
            found = detector.detect(frame)
            if found.roi:
                left, top, right, bottom = found.roi
                cv2.rectangle(frame, (left, top), (right, bottom), (0, 255, 0), 2)
            label = f"{found.state.name} score={found.score:.3f} threshold={found.threshold:.3f}"
            cv2.putText(frame, label, (20, 35), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 0), 2)
            cv2.imshow("Trackmania UI detector debug", frame)
            if cv2.waitKey(1) & 0xFF in (27, ord("q")):
                break
    cv2.destroyAllWindows()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

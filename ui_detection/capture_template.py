"""Capture a real Trackmania reference ROI and add it to detector config."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from vision.capture import TrackmaniaCapture  # noqa: E402


TEMPLATE_NAMES = ("press_a_to_start", "post_run_restart_menu", "race_finished")


def parse_roi(value: str) -> tuple[int, int, int, int]:
    try:
        values = tuple(int(part.strip()) for part in value.split(","))
    except ValueError as exc:
        raise argparse.ArgumentTypeError("ROI must be x,y,width,height pixels") from exc
    if len(values) != 4 or min(values) < 0 or values[2] <= 0 or values[3] <= 0:
        raise argparse.ArgumentTypeError("ROI must be x,y,width,height pixels")
    return values


def main() -> int:
    parser = argparse.ArgumentParser(description="Save a real Trackmania UI template")
    parser.add_argument("--name", required=True, choices=TEMPLATE_NAMES)
    parser.add_argument("--roi", type=parse_roi, help="x,y,width,height; omit for interactive selection")
    parser.add_argument("--threshold", type=float, default=0.90)
    parser.add_argument("--config", default=str(Path(__file__).with_name("templates.json")))
    parser.add_argument("--process-name", default="Trackmania.exe")
    args = parser.parse_args()
    if not 0 < args.threshold <= 1:
        parser.error("threshold must be in (0, 1]")

    with TrackmaniaCapture(process_name=args.process_name, target_fps=60.0) as capture:
        frame = capture.capture()
    roi = args.roi
    if roi is None:
        roi = tuple(int(value) for value in cv2.selectROI("Select UI template ROI", frame, False, False))
        cv2.destroyAllWindows()
    x, y, width, height = roi
    frame_h, frame_w = frame.shape[:2]
    if width <= 0 or height <= 0 or x + width > frame_w or y + height > frame_h:
        raise ValueError("selected ROI is empty or outside the captured frame")

    config_path = Path(args.config).resolve()
    template_dir = config_path.parent / "templates"
    template_dir.mkdir(parents=True, exist_ok=True)
    template_path = template_dir / f"{args.name}.png"
    if not cv2.imwrite(str(template_path), frame[y:y + height, x:x + width]):
        raise RuntimeError(f"could not save {template_path}")
    data = json.loads(config_path.read_text(encoding="utf-8")) if config_path.exists() else {"templates": []}
    state = "post_run_restart_menu" if args.name == "post_run_restart_menu" else args.name
    entry = {
        "name": args.name,
        "state": state,
        "file": f"templates/{args.name}.png",
        "roi": [x / frame_w, y / frame_h, width / frame_w, height / frame_h],
        "threshold": args.threshold,
    }
    data["templates"] = [item for item in data["templates"] if item.get("name") != args.name] + [entry]
    config_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"Saved real template: {template_path}")
    print(f"Updated detector config: {config_path}")
    print("This captures a reference only; manually validate detection before training.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

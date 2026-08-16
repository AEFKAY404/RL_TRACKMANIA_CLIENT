"""ROI template matching for UI screens that must stay outside the RL policy."""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

import cv2


class UIState(Enum):
    NO_KNOWN_INTERRUPTION = "no_known_interruption"
    PRESS_A_TO_START = "press_a_to_start"
    POST_RUN_MENU = "post_run_restart_menu"
    RACE_FINISHED = "race_finished"


@dataclass(frozen=True)
class Detection:
    state: UIState
    score: float
    threshold: float
    roi: tuple[int, int, int, int] | None
    template_name: str | None


@dataclass(frozen=True)
class _Template:
    name: str
    state: UIState
    image: object
    roi: tuple[int, int, int, int]
    threshold: float


class TemplateDetector:
    """Match grayscale templates inside normalized frame ROIs.

    Config coordinates are normalized ``x,y,width,height`` values in [0, 1],
    so references remain usable when the captured client size changes.
    """

    def __init__(self, config_path: str | Path, default_threshold: float = 0.9):
        if not 0.0 < default_threshold <= 1.0:
            raise ValueError("template threshold must be in (0, 1]")
        path = Path(config_path)
        data = json.loads(path.read_text(encoding="utf-8"))
        self.templates: list[_Template] = []
        for entry in data.get("templates", []):
            name = entry["name"]
            state_name = entry.get("state", name)
            # Countdown is timer-owned. Ignore legacy entries before reading the
            # image so a stale/missing countdown.png cannot break startup.
            if state_name in ("countdown", "race_active") or name in ("countdown", "race_active"):
                continue
            state = UIState(state_name)
            roi = tuple(float(value) for value in entry["roi"])
            if len(roi) != 4 or any(value < 0 or value > 1 for value in roi):
                raise ValueError(f"invalid normalized ROI for {name}")
            image_path = path.parent / entry.get("file", f"templates/{name}.png")
            image = cv2.imread(str(image_path), cv2.IMREAD_GRAYSCALE)
            if image is None:
                raise FileNotFoundError(f"UI template not found or unreadable: {image_path}")
            threshold = float(entry.get("threshold", default_threshold))
            if not 0.0 < threshold <= 1.0:
                raise ValueError(f"invalid threshold for {name}")
            self.templates.append(_Template(name, state, image, roi, threshold))
        required = {
            UIState.PRESS_A_TO_START,
            UIState.POST_RUN_MENU,
            UIState.RACE_FINISHED,
        }
        missing = required.difference(template.state for template in self.templates)
        if missing:
            names = ", ".join(sorted(state.value for state in missing))
            raise ValueError(f"UI detector config is missing required templates: {names}")

    @staticmethod
    def pixel_roi(frame, roi):
        height, width = frame.shape[:2]
        x, y, w, h = roi
        left, top = round(x * width), round(y * height)
        right, bottom = round((x + w) * width), round((y + h) * height)
        if not (0 <= left < right <= width and 0 <= top < bottom <= height):
            raise ValueError("template ROI falls outside captured frame")
        return left, top, right, bottom

    def detect(self, frame) -> Detection:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
        best_any = Detection(UIState.NO_KNOWN_INTERRUPTION, -1.0, 1.0, None, None)
        best_match = None
        for template in self.templates:
            bounds = self.pixel_roi(gray, template.roi)
            left, top, right, bottom = bounds
            region = gray[top:bottom, left:right]
            if region.shape[0] < template.image.shape[0] or region.shape[1] < template.image.shape[1]:
                continue
            result = cv2.matchTemplate(region, template.image, cv2.TM_CCOEFF_NORMED)
            _, score, _, _ = cv2.minMaxLoc(result)
            candidate = Detection(template.state, float(score), template.threshold, bounds, template.name)
            if candidate.score > best_any.score:
                best_any = candidate
            if candidate.score >= candidate.threshold and (
                    best_match is None or candidate.score > best_match.score):
                best_match = candidate
        if best_match is not None:
            return best_match
        return Detection(
            UIState.NO_KNOWN_INTERRUPTION, best_any.score, best_any.threshold,
            best_any.roi, best_any.template_name,
        )

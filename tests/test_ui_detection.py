import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from ui_detection.detector import TemplateDetector, UIState
from ui_detection.capture_template import TEMPLATE_NAMES


class UIDetectionTests(unittest.TestCase):
    def test_matches_only_configured_roi_and_threshold(self):
        rng = np.random.default_rng(7)
        template = rng.integers(0, 256, (12, 16), dtype=np.uint8)
        frame = np.zeros((100, 200, 3), dtype=np.uint8)
        frame[60:72, 80:96] = cv2.cvtColor(template, cv2.COLOR_GRAY2BGR)
        config = Path(__file__).with_name("fixtures") / "ui_templates.json"
        with patch("ui_detection.detector.cv2.imread", return_value=template):
            found = TemplateDetector(config).detect(frame)
        self.assertIs(found.state, UIState.PRESS_A_TO_START)
        self.assertGreaterEqual(found.score, found.threshold)
        self.assertEqual(found.roi, (80, 60, 120, 80))

    def test_missing_real_template_fails_closed_at_configuration(self):
        path = Path(__file__).with_name("fixtures") / "ui_templates.json"
        with patch("ui_detection.detector.cv2.imread", return_value=None):
            with self.assertRaises(FileNotFoundError):
                TemplateDetector(path)

    def test_legacy_missing_countdown_template_is_ignored(self):
        template = np.arange(192, dtype=np.uint8).reshape(12, 16)
        path = Path(__file__).with_name("fixtures") / "ui_templates.json"
        def load(filename, _mode):
            return None if filename.endswith("missing-countdown.png") else template
        with patch("ui_detection.detector.cv2.imread", side_effect=load):
            detector = TemplateDetector(path)
        self.assertEqual(
            {item.state for item in detector.templates},
            {UIState.PRESS_A_TO_START, UIState.POST_RUN_MENU, UIState.RACE_FINISHED},
        )

    def test_capture_tool_accepts_race_finished(self):
        self.assertIn("race_finished", TEMPLATE_NAMES)

    def test_below_threshold_means_no_known_interruption(self):
        template = np.arange(192, dtype=np.uint8).reshape(12, 16)
        frame = np.zeros((100, 200, 3), dtype=np.uint8)
        path = Path(__file__).with_name("fixtures") / "ui_templates.json"
        with patch("ui_detection.detector.cv2.imread", return_value=template), \
             patch("ui_detection.detector.cv2.minMaxLoc", return_value=(0.0, 0.888, (0, 0), (0, 0))):
            found = TemplateDetector(path).detect(frame)
        self.assertIs(found.state, UIState.NO_KNOWN_INTERRUPTION)
        self.assertEqual(found.score, 0.888)


if __name__ == "__main__":
    unittest.main()

"""Small safety-focused wrapper around vgamepad."""

from __future__ import annotations

import math
import time


def _finite_clamp(value: float, minimum: float, maximum: float, name: str) -> float:
    value = float(value)
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite")
    return min(maximum, max(minimum, value))


class VirtualGamepad:
    def __init__(self) -> None:
        try:
            import vgamepad as vg
        except ImportError as exc:
            raise RuntimeError(
                "vgamepad is not installed; run python -m pip install vgamepad"
            ) from exc
        self._vg = vg
        try:
            self._gamepad = vg.VX360Gamepad()
        except Exception as exc:
            raise RuntimeError(
                "could not create the virtual Xbox controller; verify ViGEmBus "
                f"is installed: {exc}"
            ) from exc
        self.reset()

    def apply(self, steering: float, throttle: float, brake: float) -> None:
        steering = _finite_clamp(steering, -1.0, 1.0, "steering")
        throttle = _finite_clamp(throttle, 0.0, 1.0, "throttle")
        brake = _finite_clamp(brake, 0.0, 1.0, "brake")
        self._gamepad.left_joystick_float(x_value_float=steering, y_value_float=0.0)
        self._gamepad.right_trigger_float(value_float=throttle)
        self._gamepad.left_trigger_float(value_float=brake)
        self._gamepad.update()

    def reset(self) -> None:
        self._gamepad.reset()
        self._gamepad.update()

    def give_up(self, hold_seconds: float = 0.2) -> None:
        """Tap Xbox B, Trackmania's manually verified Give Up/race reset input."""
        if not 0.0 < hold_seconds <= 1.0:
            raise ValueError("give-up hold duration must be in (0, 1] seconds")
        self.reset()
        button = self._vg.XUSB_BUTTON.XUSB_GAMEPAD_B
        self._gamepad.press_button(button=button)
        self._gamepad.update()
        try:
            time.sleep(hold_seconds)
        finally:
            self._gamepad.release_button(button=button)
            self._gamepad.update()
            self.reset()

    def press_confirm(self, hold_seconds: float = 0.2) -> None:
        """Tap Xbox A without changing steering or trigger state."""
        if not 0.0 < hold_seconds <= 1.0:
            raise ValueError("confirm hold duration must be in (0, 1] seconds")
        button = self._vg.XUSB_BUTTON.XUSB_GAMEPAD_A
        self._gamepad.press_button(button=button)
        self._gamepad.update()
        try:
            time.sleep(hold_seconds)
        finally:
            self._gamepad.release_button(button=button)
            self._gamepad.update()

    def close(self) -> None:
        self.reset()

    def __enter__(self) -> "VirtualGamepad":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

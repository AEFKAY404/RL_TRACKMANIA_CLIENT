"""Environment-control layer that keeps known Trackmania UI out of PPO."""

from __future__ import annotations

from dataclasses import dataclass

from ui_detection.detector import Detection, UIState
from vision_protocol import STATUS_ENV_PAUSED, STATUS_ENV_RECOVERING, STATUS_RACE_READY, VERSION_3, encode_status


@dataclass
class SupervisorResult:
    allow_observation: bool
    recovered: bool = False


class MenuNavigator:
    """Candidate actions kept explicit because Restart selection is not validated."""

    def __init__(self, controller, action: str = "none"):
        self.controller = controller
        self.action = action

    def select_restart(self, hold_seconds: float) -> None:
        if self.action == "none":
            raise RuntimeError("choose an explicit candidate for the standalone menu diagnostic")
        try:
            if self.action == "a":
                self.controller.press_confirm(hold_seconds)
            elif self.action == "b":
                self.controller.give_up(hold_seconds)
            else:
                raise ValueError(f"unsupported restart menu action: {self.action}")
        finally:
            self.controller.reset()


class GameSupervisor:
    """Classify captured frames and own interruption/recovery transitions."""

    def __init__(self, detector, episode, sock, capture_frame, navigator=None, *,
                 clear_stability_seconds=0.5, manual_recovery_timeout=300.0,
                 poll_seconds=0.1,
                 clock=None, sleep=None, log=print, on_interruption=None):
        import time
        self.detector = detector
        self.episode = episode
        self.sock = sock
        self.capture_frame = capture_frame
        del navigator  # Retained in the signature for diagnostic compatibility.
        if clear_stability_seconds <= 0 or manual_recovery_timeout <= 0:
            raise ValueError("UI stability and manual recovery timeout must be positive")
        self.clear_stability_seconds = clear_stability_seconds
        self.manual_recovery_timeout = manual_recovery_timeout
        self.poll_seconds = poll_seconds
        self.clock = clock or time.monotonic
        self.sleep = sleep or time.sleep
        self.log = log
        self.on_interruption = on_interruption or (lambda _state: None)

    def inspect(self, frame) -> SupervisorResult:
        detection = self.detector.detect(frame)
        unsafe = detection.state in (
            UIState.PRESS_A_TO_START,
            UIState.POST_RUN_MENU,
            UIState.RACE_FINISHED,
        )
        if not unsafe:
            return SupervisorResult(True)
        self.log(f"UI interruption detected: {detection.state.name} score={detection.score:.3f}")
        self.on_interruption(detection.state)
        self._recover(detection.state)
        return SupervisorResult(False, True)

    def _status(self, status, episode_id, episode_step=0):
        self.sock.sendall(encode_status(status, episode_id, episode_step, VERSION_3))

    def _recover(self, initial_state):
        del initial_state
        pending_id = self.episode.interrupt_for_recovery()
        self.log("RL episode interrupted by Trackmania UI")
        self._status(STATUS_ENV_PAUSED, self.episode.episode_id, self.episode.episode_step)
        self.log("Controls neutralized")
        self.log("Training paused; waiting for Trackmania UI to be cleared manually")
        self._wait_for_stable_clear()
        self.log("Trackmania UI clear and stable; environment recovery started")
        self._status(STATUS_ENV_RECOVERING, pending_id)
        self.episode.recover_countdown()
        self._status(STATUS_RACE_READY, self.episode.episode_id)
        self.log("Environment recovered")
        self.log(f"RACE_READY: episode_id={self.episode.episode_id} step=0")

    def _wait_for_stable_clear(self):
        """Wait until neither known interruption matches for a continuous interval."""
        started = self.clock()
        deadline = started + self.manual_recovery_timeout
        clear_since = None
        last_state = UIState.NO_KNOWN_INTERRUPTION
        while self.clock() < deadline:
            self.episode.controller.reset()
            detection = self.detector.detect(self.capture_frame())
            last_state = detection.state
            now = self.clock()
            if detection.state in (
                UIState.PRESS_A_TO_START,
                UIState.POST_RUN_MENU,
                UIState.RACE_FINISHED,
            ):
                clear_since = None
            elif clear_since is None:
                clear_since = now
            elif now - clear_since >= self.clear_stability_seconds:
                return
            self.sleep(self.poll_seconds)
        self.episode.controller.reset()
        raise TimeoutError(
            f"Trackmania UI manual recovery timed out after "
            f"{self.clock() - started:.3f} seconds; last_state={last_state.name}; "
            f"UI was not continuously clear for "
            f"{self.clear_stability_seconds:g} seconds within the "
            f"{self.manual_recovery_timeout:g}-second manual recovery timeout"
        )

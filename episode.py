"""Race-start state machine; menu/countdown handling stays outside the RL policy."""

from __future__ import annotations

import time
from enum import Enum, auto
from typing import Callable, Protocol


class EpisodeState(Enum):
    INITIALIZING_GAMEPAD = auto()
    GAMEPAD_WARMUP = auto()
    ACTIVATING_GAME = auto()
    WAITING_FOR_START_SCREEN = auto()
    PRESS_A = auto()
    COUNTDOWN = auto()
    RACE_ACTIVE = auto()
    RESET_REQUESTED = auto()
    NEUTRALIZING = auto()
    RESTARTING_RACE = auto()
    RECOVERING = auto()


class EpisodeController(Protocol):
    def reset(self) -> None: ...
    def press_confirm(self, hold_seconds: float = 0.2) -> None: ...
    def apply(self, steering: float, throttle: float, brake: float) -> None: ...
    def give_up(self, hold_seconds: float = 0.2) -> None: ...


class RaceStartStateMachine:
    def __init__(
        self,
        controller: EpisodeController,
        focus_game: Callable[[], bool],
        gamepad_warmup_seconds: float = 2.0,
        focus_settle_seconds: float = 0.3,
        countdown_seconds: float = 2.72,
        confirm_hold_seconds: float = 0.2,
        confirm_post_delay_seconds: float = 0.2,
        give_up_hold_seconds: float = 0.2,
        give_up_post_delay_seconds: float = 0.2,
        clock_ns: Callable[[], int] = time.perf_counter_ns,
        sleep: Callable[[float], None] = time.sleep,
        log: Callable[[str], None] = print,
    ) -> None:
        if gamepad_warmup_seconds < 0 or focus_settle_seconds < 0 or countdown_seconds <= 0:
            raise ValueError("warm-up cannot be negative and countdown must be positive")
        if not 0.0 < confirm_hold_seconds <= 1.0:
            raise ValueError("confirm hold duration must be in (0, 1] seconds")
        if confirm_post_delay_seconds < 0:
            raise ValueError("confirm post-release delay cannot be negative")
        if not 0.0 < give_up_hold_seconds <= 1.0 or give_up_post_delay_seconds < 0:
            raise ValueError("invalid give-up timing")
        self.controller = controller
        self.focus_game = focus_game
        self.gamepad_warmup_seconds = gamepad_warmup_seconds
        self.focus_settle_seconds = focus_settle_seconds
        self.countdown_seconds = countdown_seconds
        self.confirm_hold_seconds = confirm_hold_seconds
        self.confirm_post_delay_seconds = confirm_post_delay_seconds
        self.give_up_hold_seconds = give_up_hold_seconds
        self.give_up_post_delay_seconds = give_up_post_delay_seconds
        self._clock_ns = clock_ns
        self._sleep = sleep
        self._log = log
        self.state = EpisodeState.INITIALIZING_GAMEPAD
        self.episode_id = -1
        self.episode_step = 0
        self.episode_start_perf_counter_ns: int | None = None

    def _transition(self, expected: EpisodeState, target: EpisodeState) -> None:
        if self.state is not expected:
            raise RuntimeError(
                f"invalid race-start transition: {self.state.name} -> {target.name}"
            )
        self.state = target

    def reset_episode(self) -> None:
        self.controller.reset()
        self.state = EpisodeState.ACTIVATING_GAME
        self.episode_step = 0
        self.episode_start_perf_counter_ns = None

    def _neutral_wait(self, duration_seconds: float) -> None:
        """Wait on a monotonic deadline, refreshing neutral state periodically."""
        deadline_ns = self._clock_ns() + round(duration_seconds * 1e9)
        while True:
            self.controller.reset()
            remaining_ns = deadline_ns - self._clock_ns()
            if remaining_ns <= 0:
                return
            self._sleep(min(0.25, remaining_ns / 1e9))

    def warm_up_gamepad(self) -> None:
        self._transition(EpisodeState.INITIALIZING_GAMEPAD, EpisodeState.GAMEPAD_WARMUP)
        self._neutral_wait(self.gamepad_warmup_seconds)
        self._transition(EpisodeState.GAMEPAD_WARMUP, EpisodeState.ACTIVATING_GAME)
        self._log("Gamepad ready")

    def ensure_game_ready_for_input(self) -> None:
        if self.state is not EpisodeState.ACTIVATING_GAME:
            raise RuntimeError(f"cannot activate game from {self.state.name}")
        self.controller.reset()
        self._log("Activating Trackmania window")
        try:
            already_focused = self.focus_game()
        except Exception:
            self.controller.reset()
            raise
        self._log(
            "Trackmania already foreground"
            if already_focused
            else "Trackmania foreground confirmed"
        )
        self._neutral_wait(self.focus_settle_seconds)
        self._transition(EpisodeState.ACTIVATING_GAME, EpisodeState.WAITING_FOR_START_SCREEN)

    def start_episode(self, auto_confirm: bool = True) -> None:
        if self.state is EpisodeState.INITIALIZING_GAMEPAD:
            self.warm_up_gamepad()
        if self.state is EpisodeState.ACTIVATING_GAME:
            self.ensure_game_ready_for_input()
        if self.state is not EpisodeState.WAITING_FOR_START_SCREEN:
            raise RuntimeError(f"cannot start an episode from {self.state.name}")
        self.controller.reset()
        if not auto_confirm:
            self._log("Waiting for manual race start")
            input("Press Enter at GO / when controls unlock... ")
            self._activate()
            return
        self._transition(EpisodeState.WAITING_FOR_START_SCREEN, EpisodeState.PRESS_A)
        self.controller.press_confirm(self.confirm_hold_seconds)
        self._neutral_wait(self.confirm_post_delay_seconds)
        self._log("A confirm input sent")
        self._transition(EpisodeState.PRESS_A, EpisodeState.COUNTDOWN)
        self._log(f"Countdown wait started ({self.countdown_seconds:g} s)")
        self._neutral_wait(self.countdown_seconds)
        self._activate()

    def _activate(self) -> None:
        expected = (
            EpisodeState.COUNTDOWN
            if self.state is EpisodeState.COUNTDOWN
            else EpisodeState.WAITING_FOR_START_SCREEN
        )
        self._transition(expected, EpisodeState.RACE_ACTIVE)
        self.controller.reset()
        self.episode_id += 1
        self.episode_step = 0
        self.episode_start_perf_counter_ns = self._clock_ns()
        self._log("Countdown wait complete; entering RACE_ACTIVE")

    def apply_policy_action(self, action: tuple[float, float, float]) -> bool:
        if self.state is not EpisodeState.RACE_ACTIVE:
            self.controller.reset()
            return False
        self.controller.apply(*action)
        return True

    @property
    def observations_enabled(self) -> bool:
        return self.state is EpisodeState.RACE_ACTIVE

    def complete_step(self) -> None:
        if self.state is not EpisodeState.RACE_ACTIVE:
            raise RuntimeError("cannot complete an RL step before the race is active")
        self.episode_step += 1

    def reset_and_start_episode(self) -> None:
        """Neutralize, send the verified Xbox-B Give Up input, and gate countdown."""
        self._transition(EpisodeState.RACE_ACTIVE, EpisodeState.RESET_REQUESTED)
        self.controller.reset()
        self._transition(EpisodeState.RESET_REQUESTED, EpisodeState.NEUTRALIZING)
        self.controller.reset()
        self._transition(EpisodeState.NEUTRALIZING, EpisodeState.ACTIVATING_GAME)
        self.ensure_game_ready_for_input()
        self._transition(EpisodeState.WAITING_FOR_START_SCREEN, EpisodeState.RESTARTING_RACE)
        self.controller.give_up(self.give_up_hold_seconds)
        self._neutral_wait(self.give_up_post_delay_seconds)
        self._log("Race restart input sent (Xbox B / Give Up)")
        self._transition(EpisodeState.RESTARTING_RACE, EpisodeState.COUNTDOWN)
        self._log(f"Countdown wait started ({self.countdown_seconds:g} s)")
        self._neutral_wait(self.countdown_seconds)
        self._activate()

    def interrupt_for_recovery(self) -> int:
        """End the active episode and return the ID reserved for its replacement."""
        if self.state is not EpisodeState.RACE_ACTIVE:
            raise RuntimeError(f"cannot interrupt episode from {self.state.name}")
        self.controller.reset()
        self.state = EpisodeState.RECOVERING
        self.episode_start_perf_counter_ns = None
        return self.episode_id + 1

    def recover_countdown(self) -> None:
        """Gate a timer-owned recovery countdown and activate a new episode."""
        if self.state is not EpisodeState.RECOVERING:
            raise RuntimeError(f"cannot start recovery countdown from {self.state.name}")
        self.state = EpisodeState.COUNTDOWN
        self._log(f"Countdown started ({self.countdown_seconds:g} s)")
        self._neutral_wait(self.countdown_seconds)
        self._activate()

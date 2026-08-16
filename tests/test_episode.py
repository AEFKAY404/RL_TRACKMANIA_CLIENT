import unittest

from control.gamepad import VirtualGamepad
from episode import EpisodeState, RaceStartStateMachine
from vision_client import build_parser


class FakeController:
    def __init__(self):
        self.events = []

    def reset(self):
        self.events.append(("reset",))

    def press_confirm(self, hold_seconds=0.2):
        self.events.append(("confirm", hold_seconds))

    def apply(self, *action):
        self.events.append(("apply", *action))

    def give_up(self, hold_seconds=0.2):
        self.events.append(("give_up", hold_seconds))


class FakeClock:
    def __init__(self):
        self.now_ns = 1_000_000
        self.sleeps = []

    def clock(self):
        return self.now_ns

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now_ns += round(seconds * 1e9)


class FakePad:
    def __init__(self):
        self.events = []

    def press_button(self, button): self.events.append(("press", button))
    def release_button(self, button): self.events.append(("release", button))
    def update(self): self.events.append(("update",))
    def reset(self): self.events.append(("pad_reset",))


class EpisodeTests(unittest.TestCase):
    def make_machine(self, countdown=2.72):
        controller, clock = FakeController(), FakeClock()
        machine = RaceStartStateMachine(
            controller,
            focus_game=lambda: False,
            gamepad_warmup_seconds=2.0,
            focus_settle_seconds=0.3,
            countdown_seconds=countdown,
            confirm_hold_seconds=0.2,
            confirm_post_delay_seconds=0.2,
            clock_ns=clock.clock,
            sleep=clock.sleep,
            log=lambda _: None,
        )
        return machine, controller, clock

    def test_default_countdown_is_2_72_seconds(self):
        controller, clock = FakeController(), FakeClock()
        machine = RaceStartStateMachine(
            controller, focus_game=lambda: True,
            gamepad_warmup_seconds=0, focus_settle_seconds=0,
            confirm_post_delay_seconds=0, clock_ns=clock.clock,
            sleep=clock.sleep, log=lambda _: None,
        )
        self.assertEqual(machine.countdown_seconds, 2.72)
        self.assertEqual(build_parser().parse_args([]).countdown_seconds, 2.72)

    def test_episode_timer_and_step_begin_at_race_active(self):
        machine, _, clock = self.make_machine()
        self.assertIsNone(machine.episode_start_perf_counter_ns)
        machine.start_episode()
        self.assertEqual(machine.episode_step, 0)
        self.assertEqual(machine.episode_start_perf_counter_ns, clock.clock())
        self.assertTrue(machine.observations_enabled)

    def test_confirm_button_is_always_released(self):
        controller = VirtualGamepad.__new__(VirtualGamepad)
        controller._gamepad = FakePad()
        controller._vg = type("VG", (), {"XUSB_BUTTON": type("B", (), {"XUSB_GAMEPAD_A": 1})})
        VirtualGamepad.press_confirm(controller, 0.001)
        self.assertEqual(
            controller._gamepad.events,
            [("press", 1), ("update",), ("release", 1), ("update",)],
        )

    def test_confirm_button_releases_if_hold_is_interrupted(self):
        controller = VirtualGamepad.__new__(VirtualGamepad)
        controller._gamepad = FakePad()
        controller._vg = type("VG", (), {"XUSB_BUTTON": type("B", (), {"XUSB_GAMEPAD_A": 1})})
        import control.gamepad as gamepad_module
        original_sleep = gamepad_module.time.sleep
        gamepad_module.time.sleep = lambda _: (_ for _ in ()).throw(KeyboardInterrupt())
        try:
            with self.assertRaises(KeyboardInterrupt):
                VirtualGamepad.press_confirm(controller, 0.1)
        finally:
            gamepad_module.time.sleep = original_sleep
        self.assertIn(("release", 1), controller._gamepad.events)

    def test_action_ignored_and_neutral_before_active(self):
        machine, controller, _ = self.make_machine()
        self.assertFalse(machine.apply_policy_action((0.0, 1.0, 0.0)))
        self.assertNotIn(("apply", 0.0, 1.0, 0.0), controller.events)
        self.assertEqual(controller.events[-1], ("reset",))

    def test_throttle_is_ignored_during_countdown(self):
        machine, controller, _ = self.make_machine()
        machine.state = EpisodeState.COUNTDOWN
        self.assertFalse(machine.apply_policy_action((0.0, 1.0, 0.0)))
        self.assertFalse(any(event[0] == "apply" for event in controller.events))
        self.assertEqual(controller.events[-1], ("reset",))

    def test_observations_disabled_during_warmup_and_countdown(self):
        machine, _, _ = self.make_machine()
        self.assertFalse(machine.observations_enabled)
        machine.state = EpisodeState.GAMEPAD_WARMUP
        self.assertFalse(machine.observations_enabled)
        machine.state = EpisodeState.COUNTDOWN
        self.assertFalse(machine.observations_enabled)
        machine.state = EpisodeState.RACE_ACTIVE
        self.assertTrue(machine.observations_enabled)

    def test_countdown_uses_injected_monotonic_clock_and_stays_neutral(self):
        machine, controller, clock = self.make_machine(2.72)
        machine.start_episode()
        self.assertAlmostEqual(sum(clock.sleeps), 5.22)
        self.assertGreaterEqual(controller.events.count(("reset",)), 3)
        self.assertEqual(machine.state, EpisodeState.RACE_ACTIVE)

    def test_a_is_not_pressed_until_warmup_finishes(self):
        machine, controller, clock = self.make_machine()
        machine.start_episode()
        confirm_index = next(i for i, event in enumerate(controller.events) if event[0] == "confirm")
        self.assertGreaterEqual(confirm_index, 8)
        self.assertAlmostEqual(clock.now_ns / 1e9, 5.221)

    def test_logs_are_factual_and_ordered(self):
        controller, clock, logs = FakeController(), FakeClock(), []
        machine = RaceStartStateMachine(
            controller, focus_game=lambda: False,
            gamepad_warmup_seconds=2.0, focus_settle_seconds=0.3,
            countdown_seconds=2.72, confirm_hold_seconds=0.2,
            confirm_post_delay_seconds=0.2, clock_ns=clock.clock,
            sleep=clock.sleep, log=logs.append,
        )
        machine.start_episode()
        self.assertEqual(
            logs[:5],
            ["Gamepad ready", "Activating Trackmania window",
             "Trackmania foreground confirmed", "A confirm input sent",
             "Countdown wait started (2.72 s)"],
        )
        self.assertNotIn("Race confirmed", logs)

    def test_a_never_pressed_when_focus_fails(self):
        controller, clock = FakeController(), FakeClock()
        machine = RaceStartStateMachine(
            controller, lambda: (_ for _ in ()).throw(RuntimeError("focus failed")),
            clock_ns=clock.clock, sleep=clock.sleep, log=lambda _: None,
        )
        with self.assertRaisesRegex(RuntimeError, "focus failed"):
            machine.start_episode()
        self.assertFalse(any(event[0] == "confirm" for event in controller.events))
        self.assertEqual(controller.events[-1], ("reset",))
        self.assertFalse(machine.observations_enabled)

    def test_already_focused_path_proceeds_after_settle(self):
        controller, clock, logs = FakeController(), FakeClock(), []
        machine = RaceStartStateMachine(
            controller, lambda: True, gamepad_warmup_seconds=0,
            focus_settle_seconds=0.3, countdown_seconds=0.1,
            clock_ns=clock.clock, sleep=clock.sleep, log=logs.append,
        )
        machine.start_episode()
        self.assertIn("Trackmania already foreground", logs)
        self.assertTrue(machine.observations_enabled)

    def test_action_forwarded_only_after_active(self):
        machine, controller, _ = self.make_machine()
        machine.start_episode()
        self.assertTrue(machine.apply_policy_action((0.0, 1.0, 0.0)))
        self.assertEqual(controller.events[-1], ("apply", 0.0, 1.0, 0.0))

    def test_episode_step_starts_zero_then_counts_active_steps(self):
        machine, _, _ = self.make_machine()
        machine.start_episode()
        self.assertEqual(machine.episode_step, 0)
        for _ in range(300):
            machine.complete_step()
        self.assertEqual(machine.episode_step, 300)

    def test_reset_neutralizes_and_returns_to_waiting(self):
        machine, controller, _ = self.make_machine()
        machine.start_episode()
        machine.reset_episode()
        self.assertEqual(controller.events[-1], ("reset",))
        self.assertEqual(machine.state, EpisodeState.ACTIVATING_GAME)
        self.assertIsNone(machine.episode_start_perf_counter_ns)

    def test_invalid_transition_is_rejected(self):
        machine, _, _ = self.make_machine()
        machine.start_episode()
        with self.assertRaises(RuntimeError):
            machine.start_episode()

    def test_reset_neutralizes_blocks_actions_and_increments_episode_once(self):
        machine, controller, _ = self.make_machine(countdown=0.1)
        machine.start_episode()
        old_episode = machine.episode_id
        machine.complete_step()
        machine.reset_and_start_episode()
        self.assertEqual(machine.episode_id, old_episode + 1)
        self.assertEqual(machine.episode_step, 0)
        self.assertTrue(machine.observations_enabled)
        give_up_index = next(i for i, event in enumerate(controller.events) if event[0] == "give_up")
        self.assertIn(("reset",), controller.events[:give_up_index])

    def test_give_up_uses_b_and_always_releases(self):
        controller = VirtualGamepad.__new__(VirtualGamepad)
        controller._gamepad = FakePad()
        buttons = type("B", (), {"XUSB_GAMEPAD_B": 2, "XUSB_GAMEPAD_Y": 4})
        controller._vg = type("VG", (), {"XUSB_BUTTON": buttons})
        VirtualGamepad.give_up(controller, 0.001)
        self.assertIn(("press", 2), controller._gamepad.events)
        self.assertIn(("release", 2), controller._gamepad.events)
        self.assertNotIn(("press", 4), controller._gamepad.events)
        self.assertLess(
            controller._gamepad.events.index(("pad_reset",)),
            controller._gamepad.events.index(("press", 2)),
        )

    def test_give_up_releases_b_if_interrupted(self):
        controller = VirtualGamepad.__new__(VirtualGamepad)
        controller._gamepad = FakePad()
        controller._vg = type("VG", (), {"XUSB_BUTTON": type("B", (), {"XUSB_GAMEPAD_B": 2})})
        import control.gamepad as gamepad_module
        original_sleep = gamepad_module.time.sleep
        gamepad_module.time.sleep = lambda _: (_ for _ in ()).throw(KeyboardInterrupt())
        try:
            with self.assertRaises(KeyboardInterrupt):
                VirtualGamepad.give_up(controller, 0.2)
        finally:
            gamepad_module.time.sleep = original_sleep
        self.assertIn(("release", 2), controller._gamepad.events)

    def test_reset_states_block_policy_actions(self):
        machine, controller, _ = self.make_machine()
        for state in (
            EpisodeState.RESET_REQUESTED, EpisodeState.NEUTRALIZING,
            EpisodeState.RESTARTING_RACE,
        ):
            machine.state = state
            self.assertFalse(machine.apply_policy_action((0, 1, 0)))
        self.assertFalse(any(event[0] == "apply" for event in controller.events))


if __name__ == "__main__":
    unittest.main()

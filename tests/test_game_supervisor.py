import unittest

from game_supervisor import GameSupervisor
from ui_detection.detector import Detection, UIState
from vision_protocol import STATUS_ENV_PAUSED, STATUS_ENV_RECOVERING, STATUS_RACE_READY, decode_status


class FakeClock:
    def __init__(self): self.now = 0.0
    def __call__(self): return self.now
    def sleep(self, seconds): self.now += seconds


class Detector:
    def __init__(self, states):
        self.states, self.calls = list(states), 0
    def detect(self, frame):
        del frame
        index = min(self.calls, len(self.states) - 1)
        state = self.states[index]
        self.calls += 1
        score = 0.99 if state is not UIState.NO_KNOWN_INTERRUPTION else 0.888
        return Detection(state, score, 0.9, (0, 0, 1, 1), "x")


class Controller:
    def __init__(self): self.resets = 0
    def reset(self): self.resets += 1


class Episode:
    def __init__(self):
        self.controller, self.episode_id, self.episode_step = Controller(), 4, 17
        self.calls = []
    def interrupt_for_recovery(self):
        self.controller.reset(); self.calls.append("interrupt"); return 5
    def recover_countdown(self):
        self.calls.append("countdown"); self.episode_id = 5; self.episode_step = 0


class Socket:
    def __init__(self): self.sent = []
    def sendall(self, packet): self.sent.append(decode_status(packet))


class ForbiddenNavigator:
    def __init__(self): self.calls = 0
    def select_restart(self, _hold): self.calls += 1; raise AssertionError("automatic navigation")


class SupervisorTests(unittest.TestCase):
    def make(self, states, stability=0.5, timeout=300.0):
        clock, episode, sock, navigator = FakeClock(), Episode(), Socket(), ForbiddenNavigator()
        detector = Detector(states)
        supervisor = GameSupervisor(
            detector, episode, sock, lambda: object(), navigator,
            clear_stability_seconds=stability,
            manual_recovery_timeout=timeout, poll_seconds=0.1,
            clock=clock, sleep=clock.sleep, log=lambda _: None,
        )
        return supervisor, episode, sock, navigator, detector, clock

    def test_race_finished_pauses_without_buttons_then_recovers(self):
        interruptions = []
        supervisor, episode, sock, navigator, _, _ = self.make([
            UIState.RACE_FINISHED,
            UIState.RACE_FINISHED,
            UIState.NO_KNOWN_INTERRUPTION,
        ])
        supervisor.on_interruption = interruptions.append
        self.assertFalse(supervisor.inspect(object()).allow_observation)
        self.assertEqual(interruptions, [UIState.RACE_FINISHED])
        self.assertEqual(navigator.calls, 0)
        self.assertGreater(episode.controller.resets, 1)
        self.assertEqual(episode.calls, ["interrupt", "countdown"])
        self.assertEqual([item[0] for item in sock.sent],
                         [STATUS_ENV_PAUSED, STATUS_ENV_RECOVERING, STATUS_RACE_READY])

    def test_no_match_during_active_driving_continues(self):
        supervisor, episode, sock, _, _, _ = self.make([UIState.NO_KNOWN_INTERRUPTION])
        self.assertTrue(supervisor.inspect(object()).allow_observation)
        self.assertEqual(episode.calls, [])
        self.assertEqual(sock.sent, [])

    def test_press_a_pauses_manually_then_starts_new_episode(self):
        supervisor, episode, sock, navigator, detector, clock = self.make([
            UIState.PRESS_A_TO_START,
            UIState.NO_KNOWN_INTERRUPTION,
        ])
        self.assertFalse(supervisor.inspect(object()).allow_observation)
        self.assertEqual(navigator.calls, 0)
        self.assertEqual(episode.calls, ["interrupt", "countdown"])
        self.assertGreaterEqual(clock.now, 0.5)
        self.assertGreaterEqual(detector.calls, 7)  # detection + continuous-clear samples
        self.assertEqual([item[0] for item in sock.sent],
                         [STATUS_ENV_PAUSED, STATUS_ENV_RECOVERING, STATUS_RACE_READY])
        self.assertEqual(sock.sent[0][1:], (4, 17))
        self.assertEqual(sock.sent[1][1:], (5, 0))
        self.assertEqual(sock.sent[2][1:], (5, 0))

    def test_menu_pause_never_sends_navigation_button(self):
        supervisor, episode, sock, navigator, _, _ = self.make([
            UIState.POST_RUN_MENU,
            UIState.NO_KNOWN_INTERRUPTION,
        ])
        self.assertFalse(supervisor.inspect(object()).allow_observation)
        self.assertEqual(navigator.calls, 0)
        self.assertEqual(episode.calls, ["interrupt", "countdown"])
        self.assertEqual(sum(item[0] == STATUS_ENV_PAUSED for item in sock.sent), 1)

    def test_reappearing_template_resets_clear_timer(self):
        supervisor, _, _, _, detector, clock = self.make([
            UIState.PRESS_A_TO_START,
            UIState.NO_KNOWN_INTERRUPTION,
            UIState.NO_KNOWN_INTERRUPTION,
            UIState.NO_KNOWN_INTERRUPTION,
            UIState.PRESS_A_TO_START,
            UIState.NO_KNOWN_INTERRUPTION,
        ])
        supervisor.inspect(object())
        self.assertGreaterEqual(clock.now, 0.8)
        self.assertGreaterEqual(detector.calls, 10)

    def test_manual_recovery_timeout_fails_closed(self):
        supervisor, episode, sock, navigator, _, _ = self.make(
            [UIState.POST_RUN_MENU], timeout=0.3)
        with self.assertRaises(TimeoutError):
            supervisor.inspect(object())
        self.assertEqual(navigator.calls, 0)
        self.assertGreater(episode.controller.resets, 1)
        self.assertEqual([item[0] for item in sock.sent], [STATUS_ENV_PAUSED])


if __name__ == "__main__":
    unittest.main()

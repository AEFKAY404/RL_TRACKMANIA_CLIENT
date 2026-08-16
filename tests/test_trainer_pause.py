import unittest

import vision_protocol as p
from vision_client import VisionStats, wait_for_trainer_command


class FakeClock:
    def __init__(self): self.now = 0.0
    def __call__(self): return self.now


class FakeController:
    def __init__(self): self.resets = 0; self.actions = []
    def reset(self): self.resets += 1
    def apply(self, *action): self.actions.append(action)


class ScheduledSocket:
    def __init__(self, clock, events):
        self.clock = clock
        self.events = list(events)
        self.buffer = bytearray()

    def select(self, readers, writers, errors, timeout):
        del writers, errors
        if self.buffer:
            return readers, [], []
        if self.events and self.events[0][0] <= self.clock.now + timeout:
            when, data = self.events.pop(0)
            self.clock.now = when
            self.buffer.extend(data)
            return readers, [], []
        self.clock.now += timeout
        return [], [], []

    def recv(self, size):
        if not self.buffer:
            return b""
        data = bytes(self.buffer[:size])
        del self.buffer[:size]
        return data


class TrainerPauseTests(unittest.TestCase):
    def wait(self, events, safety=0.25, long=30.0):
        clock, controller, stats, logs = FakeClock(), FakeController(), VisionStats(), []
        sock = ScheduledSocket(clock, events)
        result = wait_for_trainer_command(
            sock, 2, controller, stats, safety, long,
            clock=clock, select_fn=sock.select, log=logs.append,
        )
        return result, controller, stats, logs, clock

    def test_normal_action_does_not_neutralize(self):
        packet = p.encode_action_command(3, 7, 0.5, 1, 0)
        result, controller, stats, logs, _ = self.wait([(0.1, packet)])
        self.assertEqual(result, (p.COMMAND_ACTION, (0.5, 1, 0), 3, 7))
        self.assertEqual(controller.resets, 0)
        self.assertEqual(stats.trainer_pause_count, 0)
        self.assertEqual(logs, [])

    def test_delayed_action_neutralizes_once_and_resumes(self):
        packet = p.encode_action_command(3, 7, -0.25, 1, 0)
        result, controller, stats, logs, clock = self.wait([(1.5, packet)])
        self.assertEqual(result[0], p.COMMAND_ACTION)
        self.assertEqual(controller.resets, 1)
        self.assertEqual(stats.control_neutralization_count, 1)
        self.assertEqual(stats.trainer_pause_count, 1)
        self.assertAlmostEqual(stats.total_trainer_pause_seconds, 1.5)
        self.assertAlmostEqual(stats.longest_trainer_pause_seconds, 1.5)
        self.assertEqual(clock.now, 1.5)
        self.assertEqual(len(logs), 2)

    def test_fragmented_delayed_action_keeps_same_response(self):
        packet = p.encode_action_command(9, 11, 0.1, 0.8, 0)
        events = [(0.1, packet[:4]), (0.4, packet[4:8]), (0.8, packet[8:])]
        result, controller, stats, _, _ = self.wait(events)
        self.assertEqual(result[2:], (9, 11))
        self.assertEqual(controller.resets, 1)
        self.assertEqual(stats.trainer_pause_count, 1)

    def test_long_timeout_disconnects_after_neutralizing_once(self):
        clock, controller, stats = FakeClock(), FakeController(), VisionStats()
        sock = ScheduledSocket(clock, [])
        with self.assertRaisesRegex(TimeoutError, "trainer did not respond"):
            wait_for_trainer_command(
                sock, 2, controller, stats, 0.25, 2.0,
                clock=clock, select_fn=sock.select, log=lambda _: None,
            )
        self.assertEqual(controller.resets, 1)
        self.assertEqual(stats.control_neutralization_count, 1)
        self.assertGreaterEqual(clock.now, 2.0)

    def test_peer_close_fails_immediately(self):
        clock, controller, stats = FakeClock(), FakeController(), VisionStats()
        sock = ScheduledSocket(clock, [(0.1, b"")])
        with self.assertRaises(ConnectionError):
            wait_for_trainer_command(
                sock, 2, controller, stats, 0.25, 30,
                clock=clock, select_fn=sock.select, log=lambda _: None,
            )
        self.assertEqual(controller.resets, 0)

    def test_malformed_packet_still_fails(self):
        malformed = p.COMMAND_HEADER.pack(b"BAD!", 2, p.COMMAND_ACTION, 0)
        with self.assertRaises(ValueError):
            self.wait([(0.1, malformed)])

    def test_delayed_reset_remains_reset_command(self):
        result, controller, stats, _, _ = self.wait([(0.5, p.encode_reset_command())])
        self.assertEqual(result[0], p.COMMAND_RESET_EPISODE)
        self.assertEqual(controller.resets, 1)
        self.assertEqual(stats.trainer_pause_count, 1)


if __name__ == "__main__":
    unittest.main()
